# Each environment owns its group, cache, routes, and runtime permissions.
# Keep count indexes stable so existing dev resources retain their state addresses.
resource "aws_cognito_user_group" "admin" {
  count        = 1
  name         = "admin"
  user_pool_id = aws_cognito_user_pool.users.id
  description  = "Private Predict Playoffs analytics dashboard administrators"
}

resource "aws_dynamodb_table" "admin_analytics_cache" {
  count        = 1
  name         = "${local.resource_prefix}-admin-analytics-cache"
  billing_mode = "PAY_PER_REQUEST"
  hash_key     = "cacheKey"
  attribute {
    name = "cacheKey"
    type = "S"
  }
  ttl {
    attribute_name = "expiresAt"
    enabled        = true
  }
}

resource "aws_iam_role_policy" "admin_analytics" {
  count = 1
  name  = "${local.resource_prefix}-admin-analytics"
  role  = aws_iam_role.lambda.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = concat([
      {
        Effect   = "Allow"
        Action   = ["dynamodb:GetItem", "dynamodb:UpdateItem"]
        Resource = aws_dynamodb_table.admin_analytics_cache[0].arn
      },
      {
        # Seasons reads only projected reporting fields from this environment.
        Effect   = "Allow"
        Action   = ["dynamodb:Scan"]
        Resource = aws_dynamodb_table.groups.arn
      },
      {
        Effect = "Allow"
        Action = ["ssm:GetParameter"]
        Resource = [
          "arn:aws:ssm:${var.aws_region}:${data.aws_caller_identity.current.account_id}:parameter/${local.resource_prefix}/admin-analytics/config",
          "arn:aws:ssm:${var.aws_region}:${data.aws_caller_identity.current.account_id}:parameter/${local.resource_prefix}/admin-analytics/google-service-account",
        ]
      },
      {
        Effect = "Allow"
        Action = ["logs:StartQuery"]
        Resource = [
          "arn:aws:logs:${var.aws_region}:${data.aws_caller_identity.current.account_id}:log-group:${local.analytics_log_group}",
          "arn:aws:logs:${var.aws_region}:${data.aws_caller_identity.current.account_id}:log-group:${local.analytics_log_group}:*",
        ]
      },
      {
        # AWS does not support resource-level permissions for query result IDs.
        Effect   = "Allow"
        Action   = ["logs:GetQueryResults", "logs:StopQuery"]
        Resource = "*"
      },
      ], var.environment == "prod" ? [{
        # One GoatCounter site has one hourly export quota. Share only its existing
        # metadata item; production cannot read dev reports or engagement counters.
        Effect   = "Allow"
        Action   = ["dynamodb:GetItem", "dynamodb:UpdateItem"]
        Resource = "arn:aws:dynamodb:${var.aws_region}:${data.aws_caller_identity.current.account_id}:table/${var.project_name}-dev-admin-analytics-cache"
        Condition = {
          "ForAllValues:StringEquals" = {
            "dynamodb:LeadingKeys" = ["goatcounter-export:v1:predictplayoffs"]
          }
        }
    }] : [])
  })
}

# Dev's admin preview reads production sources. Never grant writes, credential
# reads, profile access, or general access to the production report cache.
resource "aws_iam_role_policy" "analytics_preview" {
  count = var.environment == "dev" ? 1 : 0
  name  = "${local.resource_prefix}-analytics-preview"
  role  = aws_iam_role.lambda.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = concat([
      {
        Effect = "Allow"
        Action = ["logs:StartQuery"]
        Resource = [
          "arn:aws:logs:${var.aws_region}:${data.aws_caller_identity.current.account_id}:log-group:/aws/lambda/${var.project_name}-backend",
          "arn:aws:logs:${var.aws_region}:${data.aws_caller_identity.current.account_id}:log-group:/aws/lambda/${var.project_name}-backend:*",
        ]
      },
      {
        Effect   = "Allow"
        Action   = ["dynamodb:GetItem"]
        Resource = "arn:aws:dynamodb:${var.aws_region}:${data.aws_caller_identity.current.account_id}:table/${var.project_name}-admin-analytics-cache"
        Condition = {
          "ForAllValues:StringLike" = { "dynamodb:LeadingKeys" = ["engagement:v1:????-??"] }
          Null                      = { "dynamodb:LeadingKeys" = "false" }
        }
      }
      ], [for table, fields in {
        predictions = ["profileKey", "ownerId", "sport", "season", "bracketBuilt"]
        groups      = ["groupKey", "recordType", "groupId", "sports", "scoringOption", "scoringOptions", "userId", "sport", "season", "entries"]
        } : {
        Effect   = "Allow"
        Action   = ["dynamodb:Scan"]
        Resource = "arn:aws:dynamodb:${var.aws_region}:${data.aws_caller_identity.current.account_id}:table/${var.project_name}-${table}"
        Condition = {
          "ForAllValues:StringEquals" = { "dynamodb:Attributes" = fields }
          StringEquals                = { "dynamodb:Select" = "SPECIFIC_ATTRIBUTES" }
          Null                        = { "dynamodb:Attributes" = "false" }
        }
    }])
  })
}

# The player API keeps its original, single-audience JWT authorizer.
resource "aws_cognito_user_pool_client" "analytics" {
  name                          = "${local.resource_prefix}-analytics"
  user_pool_id                  = aws_cognito_user_pool.users.id
  generate_secret               = false
  explicit_auth_flows           = ["ALLOW_REFRESH_TOKEN_AUTH", "ALLOW_USER_PASSWORD_AUTH"]
  enable_token_revocation       = true
  prevent_user_existence_errors = "ENABLED"
  access_token_validity         = 1
  id_token_validity             = 1
  refresh_token_validity        = 90

  token_validity_units {
    access_token  = "hours"
    id_token      = "hours"
    refresh_token = "days"
  }
}

resource "aws_apigatewayv2_authorizer" "analytics" {
  api_id           = aws_apigatewayv2_api.api.id
  authorizer_type  = "JWT"
  identity_sources = ["$request.header.Authorization"]
  name             = "${local.resource_prefix}-analytics"

  jwt_configuration {
    audience = [aws_cognito_user_pool_client.browser.id, aws_cognito_user_pool_client.analytics.id]
    issuer   = "https://cognito-idp.${var.aws_region}.amazonaws.com/${aws_cognito_user_pool.users.id}"
  }
}

resource "aws_apigatewayv2_route" "admin_analytics" {
  for_each = toset([
    "GET /api/admin/analytics",
    "GET /api/admin/analytics/{provider}",
  ])
  api_id             = aws_apigatewayv2_api.api.id
  route_key          = each.value
  target             = "integrations/${aws_apigatewayv2_integration.lambda.id}"
  authorization_type = "JWT"
  authorizer_id      = aws_apigatewayv2_authorizer.analytics.id
}

output "admin_analytics_config_parameter" {
  value = "/${local.resource_prefix}/admin-analytics/config"
}

output "admin_google_credentials_parameter" {
  value = "/${local.resource_prefix}/admin-analytics/google-service-account"
}
