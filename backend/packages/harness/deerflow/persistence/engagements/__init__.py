"""Client engagement record: signed scope, kickoff, promises, week plan, work log.

Other packages read it through
``deerflow.persistence.engagements.service.get_engagement_snapshot`` (async)
and import it lazily inside functions. See ``backend/docs/ENGAGEMENTS.md``.
"""

from deerflow.persistence.engagements.model import EngagementRow
from deerflow.persistence.engagements.schema import SNAPSHOT_FIELDS, EngagementSnapshot

__all__ = ["SNAPSHOT_FIELDS", "EngagementRow", "EngagementSnapshot"]
