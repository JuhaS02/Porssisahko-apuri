# EventBridge Scheduler: the cloud's alarm clock. It starts the function at the
# times in var.schedule_expression, in Finnish time (summer time handled).
#
# With schedule_enabled = false (the default) the schedule exists but is DISABLED:
# the whole system is ready, it just never starts by itself.

resource "aws_scheduler_schedule" "daily" {
  name        = "${var.project_name}-daily"
  description = "Try to send the daily price email"

  schedule_expression          = var.schedule_expression
  schedule_expression_timezone = var.schedule_timezone
  state                        = var.schedule_enabled ? "ENABLED" : "DISABLED"

  flexible_time_window {
    mode = "OFF"
  }

  target {
    arn      = aws_lambda_function.daily.arn
    role_arn = aws_iam_role.scheduler.arn
    input    = jsonencode({ source = "schedule" })

    retry_policy {
      maximum_retry_attempts       = 2
      maximum_event_age_in_seconds = 900
    }
  }
}
