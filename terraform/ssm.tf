resource "random_password" "cluster_token" {
  length  = 48
  special = false
}

resource "aws_iam_role" "ssm_managed_node" {
  name = "${local.system_name}-ssm-node"

  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect = "Allow"
        Principal = {
          Service = "ssm.amazonaws.com"
        }
        Action = "sts:AssumeRole"
      }
    ]
  })
}

resource "aws_iam_role_policy_attachment" "ssm_managed_node" {
  role       = aws_iam_role.ssm_managed_node.name
  policy_arn = "arn:aws:iam::aws:policy/AmazonSSMManagedInstanceCore"
}

resource "aws_iam_role_policy_attachment" "ssm_managed_node_ses" {
  role       = aws_iam_role.ssm_managed_node.name
  policy_arn = "arn:aws:iam::aws:policy/AmazonSESFullAccess"
}

resource "aws_ssm_activation" "node" {
  count = local.desired_server_count

  name               = "${local.system_name}-node-${count.index + 1}"
  description        = "Flatcar k3s node ${count.index + 1}"
  iam_role           = aws_iam_role.ssm_managed_node.name
  registration_limit = 1

  depends_on = [
    aws_iam_role_policy_attachment.ssm_managed_node,
    aws_iam_role_policy_attachment.ssm_managed_node_ses,
  ]
}
