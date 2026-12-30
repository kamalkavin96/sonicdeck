"""Optional Chromium browser smoke test; requires playwright + installed chromium.
Supply a 16 kHz WAV through AUDIO_WAV. Uses Chromium's fake microphone (not hardware).
"""
import os, shutil
from playwright.sync_api import sync_playwright, expect
key=os.environ['APP_API_KEY']; url=os.getenv('TEST_BASE_URL','http://127.0.0.1:7860')
with sync_playwright() as p:
    args=['--no-sandbox','--use-fake-ui-for-media-stream','--use-fake-device-for-media-stream','--use-file-for-fake-audio-capture='+os.environ['AUDIO_WAV']]
    browser=p.chromium.launch(headless=True,args=args,executable_path=os.getenv("CHROMIUM_PATH") or shutil.which("chromium"))
    page=browser.new_page(permissions=['microphone'],viewport={'width':1360,'height':900}); errors=[];page.on('pageerror',lambda e:errors.append(str(e)))
    page.goto(url);page.get_by_label('Server API key').fill(key);page.get_by_role('button',name='Connect to server').click();expect(page.get_by_role('heading',name='Live transcription')).to_be_visible()
    page.get_by_role('button',name='Start recording').click();expect(page.get_by_role('button',name='Stop recording')).to_be_visible(timeout=120000)
    page.wait_for_timeout(8000);page.get_by_role('button',name='Stop recording').click();expect(page.get_by_text('Transcription completed',exact=True)).to_be_visible(timeout=120000)
    text=page.locator('.transcript-body').inner_text();assert 'transcription' in text.lower(),text
    page.get_by_role('button',name='Models',exact=True).click();expect(page.get_by_role('heading',name='English')).to_be_visible();page.get_by_role('button',name='History',exact=True).click();expect(page.get_by_role('heading',name='History')).to_be_visible()
    assert not errors,errors;print('Browser microphone pipeline:',text);browser.close()
