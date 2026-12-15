# Dot-source from the repository root to select an EXISTING profile for this
# PowerShell process and child Terraform/AWS tools. No persistent settings change.
# Keep credentials/tokens in the existing AWS credential chain, never this file.
# If local policy blocks .ps1 execution, set $env:AWS_PROFILE directly in your
# current terminal to the same existing profile name; do not change machine policy.
# Copy to ignored aws-profile.local.ps1 and edit ONLY the profile name below.
$contextOpsAwsProfile = 'REPLACE_WITH_EXISTING_PROFILE'
if ([string]::IsNullOrWhiteSpace($contextOpsAwsProfile) -or
    $contextOpsAwsProfile -eq 'REPLACE_WITH_EXISTING_PROFILE') {
    throw 'Edit aws-profile.local.ps1 with your existing AWS profile name first.'
}
$env:AWS_PROFILE = $contextOpsAwsProfile
Remove-Variable contextOpsAwsProfile
