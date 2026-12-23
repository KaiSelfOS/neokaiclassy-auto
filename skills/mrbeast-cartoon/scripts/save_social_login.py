from playwright.sync_api import sync_playwright
import os

AUTH_DIR = '/root/kai-assistant/skills/mrbeast-cartoon/auth/browser_profile'
os.makedirs(AUTH_DIR, exist_ok=True)

with sync_playwright() as p:
    browser = p.chromium.launch_persistent_context(AUTH_DIR, headless=False)
    page = browser.new_page()
    page.goto('https://studio.youtube.com')
    page2 = browser.new_page()
    page2.goto('https://www.instagram.com/')
    page3 = browser.new_page()
    page3.goto('https://www.facebook.com/')
    input('Teeno tabs (YouTube, Instagram, Facebook) mein login karne ke baad ENTER dabao...')
    browser.close()
    print('LOGIN SAVED! Ab auto-upload 100% live hai.')
