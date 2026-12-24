import os


AUTH_DIR = '/root/kai-assistant/skills/mrbeast-cartoon/auth/browser_profile'


def main() -> int:
    from playwright.sync_api import sync_playwright

    os.makedirs(AUTH_DIR, exist_ok=True)
    with sync_playwright() as p:
        browser = p.chromium.launch_persistent_context(AUTH_DIR, headless=False)
        page = browser.new_page()
        page.goto('https://studio.youtube.com', timeout=60000)
        page2 = browser.new_page()
        page2.goto('https://www.instagram.com/', timeout=60000)
        page3 = browser.new_page()
        page3.goto('https://www.facebook.com/', timeout=60000)
        input('Teeno tabs (YouTube, Instagram, Facebook) mein login karne ke baad ENTER dabao...')
        browser.close()
        print('LOGIN SAVED! Ab auto-upload 100% live hai.')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
