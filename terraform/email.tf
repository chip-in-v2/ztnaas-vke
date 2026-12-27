resource "cloudflare_email_routing_address" "support" {
  account_id = var.cloudflare_account_id
  email      = var.support_email
}

resource "cloudflare_email_routing_dns" "support" {
  zone_id = var.cloudflare_zone_id
}

resource "cloudflare_email_routing_rule" "support" {
  zone_id = var.cloudflare_zone_id
  name    = "Forward support mail"
  enabled = true

  matchers = [{
    type  = "literal"
    field = "to"
    value = "support@${var.zone}"
  }]

  actions = [{
    type  = "forward"
    value = [var.support_email]
  }]

  depends_on = [
    cloudflare_email_routing_address.support,
    cloudflare_email_routing_dns.support,
  ]
}
