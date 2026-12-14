variable "region" {
  type    = string
  default = "us-east-2"
}

variable "instance_type" {
  type    = string
  default = "t3.small"
}

variable "repo_url" {
  type    = string
  default = "https://github.com/DudeUnoob/poc_textual.git"
}

variable "repo_branch" {
  type    = string
  default = "mvp-aws-deploy"
}

variable "portkey_model" {
  type        = string
  description = "PORTKEY_MODEL (non-secret catalog slug)."
}

variable "portkey_comparison_model" {
  type        = string
  description = "PORTKEY_COMPARISON_MODEL (non-secret catalog slug)."
}

variable "portkey_base_url" {
  type    = string
  default = "https://api.portkey.ai/v1"
}

variable "budget_usd" {
  type    = number
  default = 50
}

variable "alert_email" {
  type        = string
  default     = ""
  description = "Budget alert recipient. Budget is created only if non-empty."
}

variable "mail_from" {
  description = "Address sign-up and password-reset emails come from (an SES email identity, e.g. a UT shared mailbox). Empty: links go to the web container log instead."
  type        = string
  default     = ""
}

variable "signup_domains" {
  description = "Email domains allowed to create accounts (exact match, no subdomains)."
  type        = list(string)
  default     = ["utexas.edu", "eid.utexas.edu", "my.utexas.edu"]
}
