"""What the passport's home page shows (`GET /me/home`; user decisions, 3 Dec 2026).

- Notchs this month: the customer's counted visits since the 1st, in India time.
- Rank: their place on this month's board in their home city. Ranked from the first Notch, as on
  the leaderboard: there is no minimum.
- Next step: the place they are closest to becoming a Regular at. A Regular has `REGULAR_FROM`
  counted visits there, ever: the same rule venues see in their insights, so both always agree.
  Most visits first; on a tie, the place visited last.
- Unnotched: a place in their home city they have no Notch at yet, with the most different
  customers in the last `TRENDING_DAYS` days (today included). It needs at least
  `TRENDING_MIN_CUSTOMERS`, so staff or one person can't make a place trending. On a tie, the
  place with the higher map score wins (venues/ranking.py; map ranks only compare places of one
  kind, the score compares any two). Only places the map shows are suggested.

Anything with nothing real to show is left empty (null), never made up. No count about other
customers is ever sent: only which place.
"""

from app.modules.venue_insights.service import REGULAR_FROM

TRENDING_DAYS = 7
TRENDING_MIN_CUSTOMERS = 2
# The most places, all on the same number of customers, compared by map score on a tie.
TRENDING_CANDIDATES = 20

__all__ = ["REGULAR_FROM", "TRENDING_CANDIDATES", "TRENDING_DAYS", "TRENDING_MIN_CUSTOMERS"]
