locals {
  # One root/default workspace only. New component state keys require explicit review.
  state_key  = "foundation/terraform.tfstate"
  bucket_arn = "arn:aws:s3:::${var.state_bucket_name}"
  state_arn  = "${local.bucket_arn}/${local.state_key}"
  lock_arn   = "${local.state_arn}.tflock"
  principals = sort(tolist(var.state_access_principal_arns))

  # Least-privilege backend identity policy, also rendered as an output for review.
  backend_access_statements = [
    {
      # The backend also enumerates env:/ during initialization. Object access
      # still permits only the default workspace state and its lock.
      Sid       = "ListBackendPrefixes"
      Effect    = "Allow"
      Action    = ["s3:ListBucket"]
      Resource  = local.bucket_arn
      Condition = { StringEquals = { "s3:prefix" = [local.state_key, "${local.state_key}.tflock", "env:/"] } }
    },
    {
      Sid      = "ReadWriteState"
      Effect   = "Allow"
      Action   = ["s3:GetObject", "s3:PutObject"]
      Resource = local.state_arn
    },
    {
      Sid      = "ReadWriteDeleteLock"
      Effect   = "Allow"
      Action   = ["s3:GetObject", "s3:PutObject", "s3:DeleteObject"]
      Resource = local.lock_arn
    }
  ]
}

resource "aws_s3_bucket" "state" {
  bucket        = var.state_bucket_name
  force_destroy = false
  lifecycle {
    prevent_destroy = true
  }
}

resource "aws_s3_bucket_public_access_block" "state" {
  bucket                  = aws_s3_bucket.state.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_ownership_controls" "state" {
  bucket = aws_s3_bucket.state.id
  rule {
    object_ownership = "BucketOwnerEnforced"
  }
}

resource "aws_s3_bucket_versioning" "state" {
  bucket = aws_s3_bucket.state.id
  versioning_configuration {
    status = "Enabled"
  }
  lifecycle {
    prevent_destroy = true
  }
}

resource "aws_s3_bucket_server_side_encryption_configuration" "state" {
  bucket = aws_s3_bucket.state.id
  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "AES256"
    }
  }
}

resource "aws_s3_bucket_policy" "state" {
  bucket = aws_s3_bucket.state.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = concat(
      [for statement in local.backend_access_statements : merge(statement, {
        Principal = { AWS = local.principals }
      })],
      [
        {
          Sid       = "DenyInsecureTransport"
          Effect    = "Deny"
          Principal = "*"
          Action    = "s3:*"
          Resource  = [local.bucket_arn, "${local.bucket_arn}/*"]
          Condition = { Bool = { "aws:SecureTransport" = "false" } }
        },
        {
          Sid       = "DenyUnapprovedDataPrincipals"
          Effect    = "Deny"
          Principal = "*"
          Action    = ["s3:ListBucket", "s3:GetObject*", "s3:PutObject", "s3:DeleteObject*"]
          Resource  = [local.bucket_arn, "${local.bucket_arn}/*"]
          Condition = { ArnNotEquals = { "aws:PrincipalArn" = local.principals } }
        },
        {
          Sid         = "DenyOtherObjectKeys"
          Effect      = "Deny"
          Principal   = "*"
          Action      = ["s3:GetObject*", "s3:PutObject", "s3:DeleteObject*"]
          NotResource = [local.state_arn, local.lock_arn]
        },
        {
          Sid       = "ProtectAllStateVersions"
          Effect    = "Deny"
          Principal = "*"
          Action    = ["s3:DeleteObject", "s3:DeleteObjectVersion"]
          Resource  = local.state_arn
        },
        {
          Sid       = "DenyWrongEncryptionIfSpecified"
          Effect    = "Deny"
          Principal = "*"
          Action    = "s3:PutObject"
          Resource  = "${local.bucket_arn}/*"
          Condition = { StringNotEqualsIfExists = { "s3:x-amz-server-side-encryption" = "AES256" },
          Null = { "s3:x-amz-server-side-encryption" = "false" } }
        },
        {
          Sid       = "DenyCustomerProvidedEncryption"
          Effect    = "Deny"
          Principal = "*"
          Action    = "s3:PutObject"
          Resource  = "${local.bucket_arn}/*"
          Condition = { Null = { "s3:x-amz-server-side-encryption-customer-algorithm" = "false" } }
        }
      ]
    )
  })
  # Install the access policy after protective bucket settings.
  depends_on = [aws_s3_bucket_public_access_block.state,
    aws_s3_bucket_ownership_controls.state,
    aws_s3_bucket_versioning.state,
  aws_s3_bucket_server_side_encryption_configuration.state]
}
