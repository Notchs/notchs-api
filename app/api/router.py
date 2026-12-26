"""Aggregates all module routers. Register each new module's router here."""

from fastapi import APIRouter

from app.modules.admin_panel.router import router as admin_panel_router
from app.modules.admin_users.roles_router import router as admin_roles_router
from app.modules.admin_users.router import router as admin_users_router
from app.modules.audit.router import router as audit_logs_router
from app.modules.auth.admin_router import router as admin_auth_router
from app.modules.auth.dev_router import router as auth_dev_router
from app.modules.auth.router import router as auth_router
from app.modules.auth.venue_router import router as venue_auth_router
from app.modules.claims.router import admin_router as admin_claims_router
from app.modules.claims.router import router as claims_router
from app.modules.dropdowns.router import router as dropdowns_router
from app.modules.health.router import router as health_router
from app.modules.leaderboards.router import router as leaderboards_router
from app.modules.locations.router import router as cities_router
from app.modules.passport.router import router as passport_router
from app.modules.referrals.router import router as referrals_router
from app.modules.rewards.router import admin_router as admin_rewards_router
from app.modules.rewards.router import counter_router as venue_redemptions_router
from app.modules.rewards.router import customer_router as my_rewards_router
from app.modules.rewards.router import venue_router as venue_rewards_router
from app.modules.tags.router import admin_router as admin_tags_router
from app.modules.tags.router import venue_router as venue_tags_router
from app.modules.venue_applications.admin_router import router as admin_applications_router
from app.modules.venue_applications.router import router as venue_applications_router
from app.modules.venue_insights.router import router as venue_insights_router
from app.modules.venues.counter_router import display_router, owner_router
from app.modules.venues.map_router import router as venue_map_router
from app.modules.venues.profile_router import router as venue_profile_router
from app.modules.whatsapp.dev_router import router as whatsapp_dev_router
from app.modules.whatsapp.router import router as whatsapp_router

api_router = APIRouter()

api_router.include_router(health_router)
api_router.include_router(auth_router)
api_router.include_router(venue_auth_router)
api_router.include_router(venue_applications_router)
api_router.include_router(dropdowns_router)
api_router.include_router(admin_auth_router)
api_router.include_router(admin_users_router)
api_router.include_router(admin_roles_router)
api_router.include_router(admin_applications_router)
api_router.include_router(admin_panel_router)
api_router.include_router(audit_logs_router)
api_router.include_router(leaderboards_router)
api_router.include_router(cities_router)
api_router.include_router(venue_map_router)
api_router.include_router(passport_router)
api_router.include_router(referrals_router)
api_router.include_router(claims_router)
api_router.include_router(admin_claims_router)
api_router.include_router(admin_tags_router)
api_router.include_router(venue_tags_router)
api_router.include_router(owner_router)
api_router.include_router(venue_profile_router)
api_router.include_router(venue_insights_router)
api_router.include_router(venue_rewards_router)
api_router.include_router(admin_rewards_router)
api_router.include_router(venue_redemptions_router)
api_router.include_router(my_rewards_router)
api_router.include_router(display_router)
api_router.include_router(whatsapp_router)
api_router.include_router(whatsapp_dev_router)
api_router.include_router(auth_dev_router)
