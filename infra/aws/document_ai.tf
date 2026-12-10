# Empty by default. A direct foundation model keeps inference in Singapore.
variable "document_rag_model" {
  type        = string
  default     = ""
  description = "Optional direct Bedrock model available for on-demand inference in ap-southeast-1."
  validation {
    condition     = var.document_rag_model == "" || can(regex("^(amazon|anthropic|meta|mistral|cohere|qwen|openai)\\.[a-z0-9.:-]{3,90}$", var.document_rag_model))
    error_message = "Choose a direct foundation model ID. Inference profiles are excluded."
  }
}

resource "aws_iam_role_policy" "document_generation" {
  count = var.document_rag_model == "" ? 0 : 1
  name  = "${local.name}-document-generation"
  role  = aws_iam_role.runtime.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect   = "Allow"
      Action   = "bedrock:InvokeModel"
      Resource = "arn:${data.aws_partition.current.partition}:bedrock:${var.region}::foundation-model/${var.document_rag_model}"
    }]
  })
}
