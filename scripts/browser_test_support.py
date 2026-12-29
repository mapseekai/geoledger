"""Shared sandboxed Chromium configuration and console locators."""


def add_browser_arguments(parser):
    browser = parser.add_mutually_exclusive_group()
    browser.add_argument('--chromium', help='Path to an installed Chromium executable')
    browser.add_argument('--browser-channel', help='Playwright browser channel, e.g. chrome')


def launch_browser(playwright, args):
    return playwright.chromium.launch(
        headless=True,
        executable_path=args.chromium,
        channel=args.browser_channel,
        chromium_sandbox=True,
        args=['--disable-dev-shm-usage'],
    )


def console_dialog(page):
    """Match the console modal, excluding Base UI toast and combobox dialogs."""
    return page.get_by_role('dialog').and_(page.locator('[data-slot="dialog-content"]'))
