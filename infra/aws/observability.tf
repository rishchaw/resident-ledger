variable "enable_manager_observability" {
  type        = bool
  default     = false
  description = "Allow the portal execution role to read aggregate Lambda metrics. The lifecycle deploy stage enables this for validated app images."
}

resource "aws_iam_role_policy" "manager_observability" {
  count = var.enable_manager_observability ? 1 : 0
  name  = "${local.name}-metrics-read"
  role  = aws_iam_role.runtime.name
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Action    = "cloudwatch:GetMetricData"
      Resource  = "*"
      Condition = { StringEquals = { "aws:RequestedRegion" = var.region } }
    }]
  })
}
