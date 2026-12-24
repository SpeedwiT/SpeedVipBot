"""Router registry. Order matters: bot license screens, admin routers, feature routers, start, then the fallback."""

from __future__ import annotations

from aiogram import Router


def get_routers() -> list[Router]:
    from app.handlers import botlicense, channel_join, fallback, phone_verify, service_transfer, transfer
    from app.handlers.admin import admins as admin_admins
    from app.handlers.admin import backup as admin_backup
    from app.handlers.admin import data as admin_data
    from app.handlers.admin import ai as admin_ai
    from app.handlers.admin import broadcast as admin_broadcast
    from app.handlers.admin import channel_post as admin_channel_post
    from app.handlers.admin import discounts as admin_discounts
    from app.handlers.admin import domains as admin_domains
    from app.handlers.admin import downloader as admin_downloader
    from app.handlers.admin import emoji as admin_emoji
    from app.handlers.admin import force_join as admin_force_join
    from app.handlers.admin import home as admin_home
    from app.handlers.admin import host_panel as admin_host_panel
    from app.handlers.admin import custom_buttons as admin_custom_buttons
    from app.handlers.admin import menu_toggle as admin_menu_toggle
    from app.handlers.admin import restart as admin_restart
    from app.handlers.admin import panel_install as admin_panel_install
    from app.handlers.admin import panel_manage as admin_panel_manage
    from app.handlers.admin import panels as admin_panels
    from app.handlers.admin import tunnels as admin_tunnels
    from app.handlers.admin import diagnostics as admin_diagnostics
    from app.handlers.admin import kyc as admin_kyc
    from app.handlers.admin import payments as admin_payments
    from app.handlers.admin import rates as admin_rates
    from app.handlers.admin import referral as admin_referral
    from app.handlers.admin import resell_license as admin_resell_license
    from app.handlers.admin import reseller as admin_reseller
    from app.handlers.admin import rules as admin_rules
    from app.handlers.admin import settings as admin_settings
    from app.handlers.admin import theme as admin_theme
    from app.handlers.admin import tickets as admin_tickets
    from app.handlers.admin import tutorials as admin_tutorials
    from app.handlers.admin import updater as admin_updater
    from app.handlers.admin import user_services as admin_user_services
    from app.handlers.admin import users as admin_users
    from app.handlers.admin import vendor as admin_vendor
    from app.handlers.admin import managed as admin_managed
    from app.handlers.admin import monitor as admin_monitor
    from app.handlers.admin import website as admin_website
    from app.handlers.admin import virtual as admin_virtual
    from app.handlers.admin import vpn as admin_vpn
    from app.handlers.admin import vps as admin_vps
    from app.handlers.user import ai, botshop, checkhost, custom_buttons, domain, downloader, keyboard_mode, kyc, referral, reseller, rules, start, support, tutorials, virtual, vpn, vps, wallet

    return [
        botlicense.router,
        channel_join.router,
        phone_verify.router,
        transfer.router,
        service_transfer.router,
        admin_home.router,
        admin_users.router,
        admin_user_services.router,
        admin_broadcast.router,
        admin_channel_post.router,
        admin_settings.router,
        admin_emoji.router,
        admin_theme.router,
        admin_force_join.router,
        admin_admins.router,
        admin_payments.router,
        admin_kyc.router,
        admin_rates.router,
        admin_discounts.router,
        admin_referral.router,
        admin_panels.router,
        admin_panel_manage.router,
        admin_panel_install.router,
        admin_tunnels.router,
        admin_vpn.router,
        admin_vps.router,
        admin_domains.router,
        admin_reseller.router,
        admin_tickets.router,
        admin_ai.router,
        admin_downloader.router,
        admin_tutorials.router,
        admin_backup.router,
        admin_data.router,
        admin_virtual.router,
        admin_vendor.router,
        admin_resell_license.router,
        admin_website.router,
        admin_monitor.router,
        admin_managed.router,
        admin_updater.router,
        admin_diagnostics.router,
        admin_menu_toggle.router,
        admin_rules.router,
        admin_custom_buttons.router,
        admin_host_panel.router,
        admin_restart.router,
        keyboard_mode.router,  # must run before the other user text handlers to catch menu taps
        botshop.router,
        kyc.router,
        wallet.router,
        referral.router,
        vpn.router,
        vps.router,
        domain.router,
        reseller.router,
        virtual.router,
        support.router,
        ai.router,
        tutorials.router,
        custom_buttons.router,
        rules.router,
        start.router,
        downloader.router,
        checkhost.router,
        fallback.router,
    ]
