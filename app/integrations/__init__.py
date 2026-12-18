"""Integrations with outside services (master plan step 71), one module per service. docs/integrations.md.

Plan feature ``integrations`` (Team, Business, every self-hosted install). Owners only; every change is audited.
Outgoing addresses go through the private-address guard in app/webhooks.py. Tokens are encrypted with SECRET_KEY
and never shown again.
"""
FEATURE = "integrations"
