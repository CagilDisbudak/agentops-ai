"""Imports every service's ORM models so Alembic sees the complete metadata.

Services never import each other's models at runtime; this module exists only for migrations.
"""

from agentops.agent import models as agent_models
from agentops.auth import models as auth_models
from agentops.demo import models as demo_models
from agentops.incidents import models as incident_models
from agentops.logs import models as log_models
from agentops.metrics import models as metrics_models
from agentops.notifications import models as notification_models
from agentops.rag import models as rag_models

__all__ = [
    "agent_models",
    "auth_models",
    "demo_models",
    "incident_models",
    "log_models",
    "metrics_models",
    "notification_models",
    "rag_models",
]
