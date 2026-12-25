output "server_count" {
  value = local.server_count
}

output "cluster_token" {
  value     = local.cluster_token
  sensitive = true
}

output "ssm_activations" {
  value = [
    for activation in aws_ssm_activation.node : {
      id   = activation.id
      code = activation.activation_code
    }
  ]
  sensitive = true
}

output "node_public_ips" {
  value = vultr_instance.node[*].main_ip
}

output "node_ids" {
  value = vultr_instance.node[*].id
}

output "node_internal_ips" {
  value = vultr_instance.node[*].internal_ip
}

output "container_registry" {
  value = {
    urn      = vultr_container_registry.charts.urn
    username = vultr_container_registry.charts.root_user.username
    password = vultr_container_registry.charts.root_user.password
  }
  sensitive = true
}

output "public_hostname" {
  value = "spn-manager.master-on.${var.zone}"
}
