# The bucket contains originals, OCR and a version-checked per-unit manifest.
# No bucket versioning, replication, object lock or backup copies may extend retention.
locals {
  documents_bucket = "${local.name}-documents-${data.aws_caller_identity.current.account_id}-${var.region}"
}

resource "aws_s3_bucket" "documents" {
  bucket        = local.documents_bucket
  force_destroy = false

  lifecycle {
    prevent_destroy = true
  }
}

resource "aws_s3_bucket_public_access_block" "documents" {
  bucket                  = aws_s3_bucket.documents.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_ownership_controls" "documents" {
  bucket = aws_s3_bucket.documents.id
  rule {
    object_ownership = "BucketOwnerEnforced"
  }
}

resource "aws_s3_bucket_server_side_encryption_configuration" "documents" {
  bucket = aws_s3_bucket.documents.id
  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "AES256"
    }
  }
}

resource "aws_s3_bucket_policy" "documents" {
  bucket = aws_s3_bucket.documents.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Sid       = "RequireTLS"
      Effect    = "Deny"
      Principal = "*"
      Action    = "s3:*"
      Resource  = [aws_s3_bucket.documents.arn, "${aws_s3_bucket.documents.arn}/*"]
      Condition = { Bool = { "aws:SecureTransport" = "false" } }
    }]
  })
  depends_on = [aws_s3_bucket_public_access_block.documents]
}

resource "aws_iam_role_policy" "documents" {
  name = "${local.name}-documents"
  role = aws_iam_role.runtime.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      { Effect = "Allow", Action = ["s3:ListBucket"], Resource = aws_s3_bucket.documents.arn },
      { Effect = "Allow", Action = ["s3:GetObject", "s3:PutObject"],
      Resource = ["${aws_s3_bucket.documents.arn}/catalog/*", "${aws_s3_bucket.documents.arn}/files/*"] },
      { Effect = "Allow", Action = ["s3:DeleteObject"], Resource = "${aws_s3_bucket.documents.arn}/files/*" }
    ]
  })
}

# A separate private invocation keeps cleanup working when the public app is paused.
resource "aws_iam_role" "retention" {
  name = "${local.name}-retention"
  assume_role_policy = jsonencode({
    Version   = "2012-10-17"
    Statement = [{ Effect = "Allow", Principal = { Service = "lambda.amazonaws.com" }, Action = "sts:AssumeRole" }]
  })
}

resource "aws_cloudwatch_log_group" "retention" {
  name              = "/aws/lambda/${local.name}-retention"
  retention_in_days = 7
}

resource "aws_iam_role_policy" "retention" {
  name = "${local.name}-retention"
  role = aws_iam_role.retention.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      { Effect = "Allow", Action = ["s3:ListBucket"], Resource = aws_s3_bucket.documents.arn },
      { Effect = "Allow", Action = ["s3:GetObject", "s3:PutObject"], Resource = "${aws_s3_bucket.documents.arn}/catalog/*" },
      { Effect = "Allow", Action = ["s3:DeleteObject"], Resource = "${aws_s3_bucket.documents.arn}/files/*" },
      { Effect = "Allow", Action = ["logs:CreateLogStream", "logs:PutLogEvents"], Resource = "${aws_cloudwatch_log_group.retention.arn}:*" }
    ]
  })
}

resource "aws_lambda_function" "retention" {
  function_name = "${local.name}-retention"
  role          = aws_iam_role.retention.arn
  package_type  = "Image"
  image_uri     = var.image_uri
  architectures = ["x86_64"]
  memory_size   = 512
  timeout       = 300
  image_config {
    command = ["ticketpilot.document_store.handler"]
  }
  environment {
    variables = {
      STORAGE_MODE    = "dynamodb"
      DOCUMENT_BUCKET = aws_s3_bucket.documents.id
    }
  }
  depends_on = [aws_iam_role_policy.retention]
}

resource "aws_cloudwatch_event_rule" "retention" {
  name                = "${local.name}-retention"
  schedule_expression = "cron(5 16 * * ? *)"
}

resource "aws_lambda_permission" "retention" {
  statement_id   = "PrivateRetentionSchedule"
  action         = "lambda:InvokeFunction"
  function_name  = aws_lambda_function.retention.function_name
  principal      = "events.amazonaws.com"
  source_arn     = aws_cloudwatch_event_rule.retention.arn
  source_account = data.aws_caller_identity.current.account_id
}

resource "aws_cloudwatch_event_target" "retention" {
  rule = aws_cloudwatch_event_rule.retention.name
  arn  = aws_lambda_function.retention.arn

  retry_policy {
    maximum_event_age_in_seconds = 21600
    maximum_retry_attempts       = 3
  }
  depends_on = [aws_lambda_permission.retention]
}
