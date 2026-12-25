variable "aws_account_id" {
  description = "Confirmed target AWS account ID; never infer this from an example."
  type        = string
  nullable    = false
  validation {
    condition     = can(regex("^[0-9]{12}$", var.aws_account_id))
    error_message = "Provide the confirmed 12-digit AWS account ID."
  }
}

variable "aws_region" {
  description = "Confirmed commercial AWS region for the state bucket (no implicit account binding)."
  type        = string
  nullable    = false
  validation {
    condition     = can(regex("^(af|ap|ca|eu|il|me|mx|sa|us)-[a-z]+-[1-9][0-9]*$", var.aws_region))
    error_message = "Provide a commercial AWS region, such as us-east-1."
  }
}

variable "state_bucket_name" {
  description = "Globally unique dedicated state bucket name; no application artifacts go here."
  type        = string
  nullable    = false
  validation {
    condition = can(regex("^contextops-tfstate-[a-z0-9][a-z0-9-]{0,43}[a-z0-9]$", var.state_bucket_name)) && !anytrue([
      for suffix in ["-s3alias", "--ol-s3", "--x-s3", "--table-s3", "--vector-s3"] : endswith(var.state_bucket_name, suffix)
    ])
    error_message = "Use contextops-tfstate- followed by 2-45 lowercase letters/digits/hyphens, ending alphanumeric."
  }
}

variable "state_access_principal_arns" {
  description = "Existing same-account IAM role/user ARNs allowed backend data access. Use IAM role ARNs, never STS session ARNs. Include the migration operator. No IAM principals are created."
  type        = set(string)
  nullable    = false
  validation {
    condition = length(var.state_access_principal_arns) > 0 && length(var.state_access_principal_arns) <= 5 && alltrue([
      for arn in var.state_access_principal_arns :
      length(arn) <= 600 && can(regex("^arn:aws:iam::${var.aws_account_id}:(role|user)/[A-Za-z0-9+=,.@_/-]+$", arn))
    ])
    error_message = "Supply one to five existing IAM user/role ARN in the confirmed account; root, wildcards and STS sessions are forbidden."
  }
}
