output "state_bucket_name" {
  value       = aws_s3_bucket.state.id
  description = "Dedicated Terraform state bucket, not application artifact storage."
}

output "remote_backend_configuration" {
  description = "Non-secret S3 backend settings for the later approved migration; credentials must stay in the AWS chain."
  value = {
    bucket              = var.state_bucket_name
    key                 = local.state_key
    region              = var.aws_region
    encrypt             = true
    use_lockfile        = true
    allowed_account_ids = [var.aws_account_id]
  }
  depends_on = [aws_s3_bucket_policy.state]
}

output "backend_access_policy_json" {
  description = "Reviewable identity policy for the exact state/lock only. This does not grant infrastructure management or recovery permissions."
  value = jsonencode({
    Version   = "2012-10-17"
    Statement = local.backend_access_statements
  })
}
