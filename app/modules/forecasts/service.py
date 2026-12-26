"""What other modules may use from forecasts (ADR 0043, 20b): what the checks turn into
warnings, the figures Checks → Settings changes, and the cards on a customer's, a draft
invoice's and a project's own page. The caller decides who sees them."""

from app.modules.forecasts import cash, customers, projects, setup, stock
from app.modules.forecasts.common import settings
from app.modules.forecasts.models import ForecastSettings

__all__ = ["ForecastSettings", "cash", "customers", "projects", "settings", "setup", "stock"]
