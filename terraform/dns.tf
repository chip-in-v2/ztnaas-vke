resource "cloudflare_dns_record" "node" {
  for_each = var.boot_nodes && !local.production ? {
    for index, instance in vultr_instance.node : index => instance.main_ip
  } : {}

  zone_id = var.cloudflare_zone_id
  name    = "spn-manager.master-on.${var.zone}"
  content = each.value
  type    = "A"
  ttl     = 1
  proxied = false
  comment = "${local.system_name} staging origin ${tonumber(each.key) + 1}"
}

resource "cloudflare_dns_record" "spn_hub" {
  for_each = var.boot_nodes ? {
    for index, instance in vultr_instance.node : index => instance.main_ip
  } : {}

  zone_id = var.cloudflare_zone_id
  name    = "spn-hub.${var.zone}"
  content = each.value
  type    = "A"
  ttl     = 60
  proxied = false
  comment = "${local.system_name} SPN Hub node ${tonumber(each.key) + 1}"
}

resource "cloudflare_load_balancer_monitor" "https" {
  count = local.production ? 1 : 0

  account_id       = var.cloudflare_account_id
  description      = "ZTNaaS HTTPS origin health"
  expected_codes   = "2xx,3xx"
  interval         = 60
  method           = "GET"
  path             = "/"
  retries          = 2
  timeout          = 5
  type             = "https"
  consecutive_down = 3
  consecutive_up   = 2
}

resource "cloudflare_load_balancer_pool" "production" {
  count = local.production ? 1 : 0

  account_id    = var.cloudflare_account_id
  name          = "${local.system_name}-origins"
  monitor       = cloudflare_load_balancer_monitor.https[0].id
  check_regions = ["WNAM", "ENAM", "WEU"]

  origins = [
    for index, instance in vultr_instance.node : {
      name    = "node-${index + 1}"
      address = instance.main_ip
      enabled = true
      weight  = 1
    }
  ]
}

resource "cloudflare_load_balancer" "production" {
  count = local.production ? 1 : 0

  zone_id       = var.cloudflare_zone_id
  name          = "spn-manager.master-on.${var.zone}"
  description   = "ZTNaaS production HTTPS origins"
  default_pools = [cloudflare_load_balancer_pool.production[0].id]
  fallback_pool = cloudflare_load_balancer_pool.production[0].id
  proxied       = true
}
