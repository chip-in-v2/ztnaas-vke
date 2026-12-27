variable "stage" {
  type        = string
  description = "Deployment stage: staging uses one node and production uses three."

  validation {
    condition     = contains(["staging", "production"], var.stage)
    error_message = "stage must be either staging or production."
  }
}

variable "server_count" {
  type        = number
  description = "Node count override used by the phased deploy script."
  default     = null
  nullable    = true

  validation {
    condition     = var.server_count == null || var.server_count >= 1
    error_message = "server_count must be at least one."
  }
}

variable "boot_nodes" {
  type        = bool
  description = "Whether rendered Ignition should be attached to node resources."
  default     = false
}

variable "zone" {
  type        = string
  description = "Cloudflare DNS zone managed by this deployment."
}

variable "cloudflare_zone_id" {
  type        = string
  description = "Cloudflare zone identifier resolved before Terraform is run."
}

variable "cloudflare_account_id" {
  type        = string
  description = "Cloudflare account identifier."
}

variable "cloudflare_access_token" {
  type        = string
  description = "Cloudflare API token with DNS and Email Routing access."
  sensitive   = true
}

variable "support_email" {
  type        = string
  description = "Destination mailbox for support@ZONE through Cloudflare Email Routing."

  validation {
    condition     = can(regex("^[^@]+@[^@]+\\.[^@]+$", var.support_email))
    error_message = "support_email must be a valid email address."
  }
}

variable "vultr_api_key" {
  type        = string
  description = "Vultr API key."
  sensitive   = true
}

variable "vultr_region" {
  type        = string
  description = "Vultr region identifier."
  default     = "nrt"

  validation {
    condition     = length(trimspace(var.vultr_region)) > 0
    error_message = "vultr_region must not be empty."
  }
}

variable "vultr_server_plan" {
  type        = string
  description = "Vultr server plan identifier."
  default     = "vc2-6c-16gb"
}

variable "vultr_os_id" {
  type        = number
  description = "Vultr Flatcar Container Linux Stable OS identifier."
}

variable "vultr_registry_plan" {
  type        = string
  description = "Vultr Container Registry plan."
  default     = "start_up"
}

variable "aws_region" {
  type        = string
  description = "AWS region used for Systems Manager."
}

variable "cluster_token" {
  type        = string
  description = "Optional externally-managed k3s token."
  default     = null
  nullable    = true
  sensitive   = true
}

variable "step_ca_url" {
  type        = string
  description = "step-ca API URL."
}

variable "step_ca_fingerprint" {
  type        = string
  description = "step-ca root certificate fingerprint."
  sensitive   = true
}

variable "ssm_sysext_url" {
  type        = string
  description = "URL of the AWS SSM Agent x86-64 system extension image."
  default     = ""
}

variable "ssm_sysext_sha256" {
  type        = string
  description = "SHA-256 hash of the AWS SSM Agent system extension image."
  default     = ""
}

locals {
  desired_server_count = var.stage == "production" ? 3 : 1
  server_count         = coalesce(var.server_count, local.desired_server_count)
  production           = var.stage == "production"
  cluster_token        = coalesce(var.cluster_token, random_password.cluster_token.result)
  system_name          = "ztnaas-${var.stage}"
}
