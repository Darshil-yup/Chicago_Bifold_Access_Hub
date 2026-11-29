"""
Mailer package for Chicago BiFold Access Hub.
Provides durable outbox queuing, safe notifications, and multi-provider delivery (SMTP, console, fake).
"""
from mailer.notify import notify

__all__ = ["notify"]
