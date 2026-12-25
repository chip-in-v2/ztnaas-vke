provider "aws" {
  region = var.aws_region
}

provider "cloudflare" {
  api_token = var.cloudflare_access_token
}

provider "vultr" {
  api_key = var.vultr_api_key
}
