# Tell someone when things break: if the function fails (e.g. Gmail refuses the
# password or the price site is down), CloudWatch raises an alarm, which sends a
# message to an SNS topic, which emails you.

resource "aws_sns_topic" "alerts" {
  name = "${var.project_name}-alerts"
}

# Only created when alarm_email is set. `count` = 0 or 1 is the usual way to make
# a resource optional in Terraform.
resource "aws_sns_topic_subscription" "alerts_email" {
  count     = var.alarm_email == "" ? 0 : 1
  topic_arn = aws_sns_topic.alerts.arn
  protocol  = "email"
  endpoint  = var.alarm_email
}

resource "aws_cloudwatch_metric_alarm" "lambda_errors" {
  alarm_name        = "${var.project_name}-daily-errors"
  alarm_description = "The daily email function failed"
  namespace         = "AWS/Lambda"
  metric_name       = "Errors"
  dimensions        = { FunctionName = aws_lambda_function.daily.function_name }

  # Alarm if there was at least one error within an hour. No runs = no problem.
  statistic           = "Sum"
  period              = 3600
  evaluation_periods  = 1
  threshold           = 0
  comparison_operator = "GreaterThanThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_sns_topic.alerts.arn]
}
