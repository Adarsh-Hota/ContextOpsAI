# NOT loaded automatically. Copy to backend.hcl (ignored), then fill confirmed values.
# Bootstrap creates this bucket with LOCAL state before any remote initialization.
bucket              = "REPLACE_WITH_CONFIRMED_BUCKET"
key                 = "foundation/terraform.tfstate"
region              = "REPLACE_WITH_CONFIRMED_REGION"
allowed_account_ids = ["REPLACE_WITH_CONFIRMED_ACCOUNT_ID"]
encrypt             = true
use_lockfile        = true
# Default workspace only. Do not put credentials in backend configuration.
