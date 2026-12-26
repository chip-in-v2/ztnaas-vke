resource "vultr_vpc" "cluster" {
  description    = "${local.system_name} internal network"
  region         = var.vultr_region
  v4_subnet      = "10.42.0.0"
  v4_subnet_mask = 24
}

resource "vultr_firewall_group" "cluster" {
  description = "${local.system_name} public ingress"
}

resource "vultr_firewall_rule" "https_tcp" {
  firewall_group_id = vultr_firewall_group.cluster.id
  protocol          = "tcp"
  ip_type           = "v4"
  subnet            = "0.0.0.0"
  subnet_size       = 0
  port              = "443"
  source            = local.production ? "cloudflare" : ""
  notes             = local.production ? "HTTPS from Cloudflare" : "HTTPS from the internet"
}

resource "vultr_firewall_rule" "https_udp" {
  firewall_group_id = vultr_firewall_group.cluster.id
  protocol          = "udp"
  ip_type           = "v4"
  subnet            = "0.0.0.0"
  subnet_size       = 0
  port              = "443"
  source            = local.production ? "cloudflare" : ""
  notes             = local.production ? "QUIC from Cloudflare" : "QUIC from the internet"
}

resource "vultr_firewall_rule" "spn_udp" {
  firewall_group_id = vultr_firewall_group.cluster.id
  protocol          = "udp"
  ip_type           = "v4"
  subnet            = "0.0.0.0"
  subnet_size       = 0
  port              = "4433"
  notes             = "SPN Hub QUIC"
}

resource "vultr_container_registry" "charts" {
  name   = replace("${local.system_name}charts", "-", "")
  region = var.vultr_region
  plan   = var.vultr_registry_plan
  public = false
}

resource "vultr_instance" "node" {
  count = local.server_count

  label             = "${local.system_name}-${count.index + 1}"
  hostname          = "${local.system_name}-${count.index + 1}"
  region            = var.vultr_region
  plan              = var.vultr_server_plan
  os_id             = var.vultr_os_id
  vpc_ids           = [vultr_vpc.cluster.id]
  firewall_group_id = vultr_firewall_group.cluster.id
  user_data         = var.boot_nodes ? file("${path.module}/../rendered/ignition-${count.index + 1}.json") : ""
  activation_email  = false
  tags              = ["ztnaas-vke", var.stage, "k3s"]
}
