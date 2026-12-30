# Practice environment: LocalStack on your own machine. Costs nothing.
#   cd infra
#   tflocal init
#   tflocal apply -var-file=envs/local.tfvars
#
# Email goes to Mailpit (docker compose), so nothing reaches real inboxes.
# Open http://localhost:8025 to read the emails.

# "mailpit" = the container's name on the shared Docker network
smtp_host     = "mailpit"
smtp_port     = 1025
smtp_security = "none"
smtp_user     = ""
from_address  = "apuri@example.test"

# Flip to true to practise turning the schedule on.
schedule_enabled = false
