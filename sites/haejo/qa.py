#!/usr/bin/env python3
"""Browser checks for the served Haejo pages. Playwright is a QA-only dependency."""
import argparse
import json
from pathlib import Path
from urllib.parse import urlsplit
from playwright.sync_api import sync_playwright

DMG = 'https://github.com/Open330/haejo/releases/download/v1.0.8/Haejo-1.0.8-arm64.dmg'
SECTIONS = ['tasks', 'direct', 'history', 'flow', 'install', 'faq']
GUIDE_SECTIONS = ['start', 'playbooks', 'repeat', 'verify', 'troubleshoot']
TASKS = ('calculator', 'textedit', 'finder')
PAGES = {'ko': '', 'en': 'en/', 'ko_guide': 'guide/', 'en_guide': 'en/guide/',
         'ko_bench': 'benchmarks/', 'en_bench': 'en/benchmarks/'}
WIDTHS = [320, 360, 390, 768, 1024, 1440, 1600]


def copied_prompt(page, prompt_id):
    button = page.locator(f'button[data-copy="{prompt_id}"]')
    prompt = page.locator(f'#{prompt_id}')
    if button.count() != 1 or prompt.count() != 1:
        return False
    page.evaluate('delete window.__copied')
    button.click()
    return (page.evaluate('window.__copied') == prompt.inner_text().strip()
            and page.locator('.clipboard-fallback').count() == 0)


def audit(url, output, axe_source=None, browser_executable=None):
    output.mkdir(parents=True, exist_ok=True)
    output.chmod(0o700)
    base = url.rstrip('/') + '/'
    checks, errors, requests, accessibility = {}, [], [], {}
    origin = urlsplit(base)

    def run_axe(page, name):
        if axe_source:
            page.evaluate(axe_source)
            result = page.evaluate('axe.run()')
            accessibility[name] = result
            checks['axe_' + name] = not result['violations']

    with sync_playwright() as runtime:
        browser = runtime.chromium.launch(executable_path=browser_executable)
        context = browser.new_context(viewport={'width': 1440, 'height': 900})
        context.add_init_script('''
          Object.defineProperty(navigator,'clipboard',{value:undefined});
          const nativeCopy=document.execCommand.bind(document);
          document.execCommand=(name,...args)=>{
            if(name==='copy')window.__copied=document.querySelector('textarea.clipboard-fallback')?.value;
            return nativeCopy(name,...args);
          };
        ''')
        for name, path in PAGES.items():
            page = context.new_page()
            page.on('pageerror', lambda error: errors.append(str(error)))
            page.on('request', lambda request: requests.append(request.url))
            page.on('console', lambda message: errors.append(message.text) if message.type == 'error' else None)
            response = page.goto(base + path, wait_until='networkidle')
            home = name in ('ko', 'en')
            guide = name.endswith('_guide')
            lang = name[:2]
            other = 'en' if lang == 'ko' else 'ko'
            checks[name + '_http_200'] = response.status == 200
            checks[name + '_lang'] = page.locator('html').get_attribute('lang') == lang
            checks[name + '_one_h1'] = page.locator('h1').count() == 1
            checks[name + '_csp'] = "default-src 'none'" in (page.locator('meta[http-equiv="Content-Security-Policy"]').get_attribute('content') or '')
            checks[name + '_no_inline_handlers_or_styles'] = page.evaluate(
                '''() => ![...document.querySelectorAll('*')].some(e => e.hasAttribute('style') ||
                    [...e.attributes].some(a => a.name.startsWith('on'))) && !document.querySelector('style, script:not([src])')''')
            checks[name + '_hreflang'] = page.locator('link[rel="alternate"]').evaluate_all(
                '(items)=>["ko","en","x-default"].every(l=>items.some(e=>e.hreflang===l&&e.href.startsWith("https://open330.github.io/haejo/")))')
            switch = page.request.get(page.locator('.nav-side a[hreflang]').evaluate('(a)=>a.href'))
            switch_name = other + ('_guide' if guide else '_bench' if name.endswith('_bench') else '')
            checks[name + '_language_switch'] = (switch.status == 200 and f'lang="{other}"' in switch.text()
                                                 and switch.url == base + PAGES[switch_name])
            if guide:
                checks[name + '_links_to_install'] = page.locator('.nav-cta').evaluate(
                    '(e, url)=>e.href===url', base + PAGES[lang] + '#install')
                checks[name + '_links_to_local_benchmarks'] = page.locator('main a').evaluate_all(
                    '(links, url)=>links.some(link=>link.href===url)', base + PAGES[lang + '_bench'])
            else:
                checks[name + '_download_is_current_release'] = page.locator('a[href*="/releases/download/"]').evaluate_all(
                    '(items, dmg)=>items.length>=2&&items.every(e=>e.href===dmg)', DMG)
            checks[name + '_images_loaded_with_alt_and_size'] = page.locator('img').evaluate_all(
                '''async (items) => { for (const e of items) { e.loading = 'eager'; try { await e.decode(); } catch (x) { return false; } }
                    return items.every(e => e.naturalWidth > 0 && e.hasAttribute('alt') && e.width && e.height); }''')
            checks[name + '_anchors_resolve'] = page.evaluate('''() => [...document.querySelectorAll('a[href^="#"]')]
              .every(a=>!a.hash||document.getElementById(decodeURIComponent(a.hash.slice(1))))''')
            local = page.locator('a[href]').evaluate_all(
                '(items)=>[...new Set(items.map(e=>e.href.split("#")[0]).filter(h=>h.startsWith(location.origin)))]')
            checks[name + '_local_links_resolve'] = all(page.request.get(link).status == 200 for link in local)
            checks[name + '_external_links_are_isolated'] = page.locator('a[target="_blank"]').evaluate_all(
                '(items)=>items.every(e=>e.rel.includes("noopener"))')
            checks[name + '_vector_icons_render'] = page.locator('svg.icon use').evaluate_all(
                '(items)=>items.every(e=>e.getBBox().width>0&&e.getBBox().height>0)')
            page.keyboard.press('Tab')
            checks[name + '_skip_link_first'] = page.locator('.skip').evaluate('(e)=>e===document.activeElement')
            page.keyboard.press('Enter')
            checks[name + '_skip_focuses_main'] = page.evaluate('document.activeElement.id==="main"')
            checks[name + '_focus_ring'] = page.locator('.nav-cta').evaluate(
                '(e)=>{e.focus();return e.matches(":focus-visible")&&parseFloat(getComputedStyle(e).outlineWidth)>=2}')

            if home:
                checks[name + '_section_order'] = page.locator('main > section[id]').evaluate_all('(items)=>items.map(e=>e.id)') == SECTIONS
                checks[name + '_header_links_to_sections'] = page.locator('.nav-links a').evaluate_all('(items)=>items.map(e=>e.hash.slice(1))') == SECTIONS
                checks[name + '_links_to_guide'] = (page.locator('.nav-side a[href="guide/"]').count() == 1
                                                    and page.locator('main a[href="guide/"]').count() > 0)
                checks[name + '_task_examples'] = page.locator('#tasks .task-list > .task-card h3').count() == len(TASKS)
                checks[name + '_calculator_expected_result'] = '408' in page.locator('#tasks').inner_text()
                for task in TASKS:
                    checks[f'{name}_copy_task_{task}'] = copied_prompt(page, f'task-{task}-prompt')
                checks[name + '_film_text_alternative'] = page.locator('#film details.film-summary ol > li').count() == 3
                checks[name + '_one_film'] = page.locator('.film video').evaluate_all(
                    '(items, lang)=>items.length===1&&items.every(e=>e.controls&&!e.autoplay&&e.preload==="none"&&e.poster.includes("haejo-film."+lang)&&e.getAttribute("aria-label"))', lang)
                video = page.locator('.film video')
                video.evaluate('(e)=>e.load()')
                page.wait_for_function('()=>document.querySelector(".film video").readyState>=2')
                checks[name + '_film_decodes'] = video.evaluate('(e)=>e.duration>30&&e.videoWidth===1920&&!e.error')
                clip = page.locator('#direct .scene video')
                checks[name + '_direct_clip_markup'] = clip.evaluate_all(
                    '(items)=>items.length===1&&items.every(e=>!e.autoplay&&e.muted&&!e.loop&&e.playsInline&&e.controls&&e.paused&&e.preload==="metadata"&&e.poster.includes("haejo-direct.poster")&&e.width===1000&&e.height===1010&&e.getAttribute("aria-label")&&[...e.querySelectorAll("source")].every(s=>s.type==="video/mp4"))')
                clip.evaluate('(e)=>e.play()')
                page.wait_for_function('()=>document.querySelector("#direct .scene video").readyState>=2')
                checks[name + '_direct_clip_decodes'] = clip.evaluate('(e)=>e.duration>=8&&e.duration<=15&&e.videoWidth===1000&&e.videoHeight===1010&&!e.error')
                checks[name + '_direct_clip_fills_scene'] = page.evaluate('''() => { const v = document.querySelector('#direct .scene video').getBoundingClientRect(),
                    s = document.querySelector('#direct .scene').getBoundingClientRect(); return Math.abs(v.width - s.width) < 3 && Math.abs(v.width / v.height - 1000 / 1010) < 0.01; }''')
                played = clip.evaluate('(e)=>!e.paused')
                clip.evaluate('(e)=>e.pause()')
                checks[name + '_direct_clip_plays_and_pauses'] = played and clip.evaluate('(e)=>e.paused')
                checks[name + '_direct_caption_names_sources'] = all(word in page.locator('#direct figcaption').inner_text() for word in ('Safari', 'TextEdit'))
                browser_faq = page.locator('#faq-browser').text_content() or ''
                checks[name + '_native_and_optional_browser_routes'] = (
                    'Safari' in page.locator('#direct').inner_text()
                    and all(term in browser_faq for term in ('Safari', 'Chromium', 'haejo web install')))
                checks[name + '_measured_scope_once'] = page.evaluate('(document.body.innerText.match(/Safari 27\\.2/g)||[]).length===1')
                checks[name + '_seven_step_flow'] = page.locator('.flow-steps li').count() == 7
                flow = page.request.get(base + 'assets/expense-entry.flow.json')
                source = flow.json()
                checks[name + '_flow_matches_source'] = (flow.status == 200 and source['name'] == 'expense-entry' and len(source['steps']) == 7
                    and page.locator('.flow-steps code').evaluate_all('(items)=>items.slice(0,6).map(e=>e.textContent.slice(2,-2))') == list(source['params']))
                checks[name + '_replay_adds_up'] = page.locator('.replay li b').evaluate_all(
                    '(items)=>Math.abs(items.reduce((s,e)=>s+parseFloat(e.textContent.replace(/[^0-9.]/g,"")),0)-20.7)<0.01&&items.length===6')
                checks[name + '_three_install_steps'] = page.locator('.steps > li').count() == 3
                checks[name + '_copy_prompt'] = copied_prompt(page, 'first-prompt')
                checks[name + '_first_prompt_is_calculation'] = all(
                    number in page.locator('#first-prompt').inner_text() for number in ('12', '34'))
                checks[name + '_uncertain_outcome_answer'] = page.locator('#faq-outcome summary').count() == 1
                first = page.locator('.faq-list details').first
                first.locator('summary').click()
                checks[name + '_faq_opens'] = first.get_attribute('open') is not None
                checks[name + '_faq_links_benchmarks'] = page.locator('.faq-list a[href="benchmarks/"]').count() == 1
                first.locator('summary').click()
            elif guide:
                checks[name + '_section_order'] = page.locator('main section[id] > h2').evaluate_all(
                    '(items)=>items.map(e=>e.parentElement.id).filter(id=>id)') == GUIDE_SECTIONS
                checks[name + '_header_links_to_sections'] = page.locator('.nav-links a').evaluate_all(
                    '(items)=>items.map(e=>e.hash.slice(1))') == GUIDE_SECTIONS
                checks[name + '_playbook_topics'] = all(
                    page.locator(f'#playbooks #{task}').count() == 1 for task in TASKS)
                checks[name + '_calculator_expected_result'] = '408' in page.locator('#calculator').inner_text()
                for task in TASKS:
                    checks[f'{name}_copy_playbook_{task}'] = copied_prompt(page, f'prompt-{task}')
                checks[name + '_copy_replay_prompt'] = copied_prompt(page, 'prompt-replay')
                rows = page.locator('#repeat .replay-results tbody tr').evaluate_all(
                    '(rows)=>rows.map(row=>[...row.cells].slice(0,2).map(cell=>cell.textContent.trim()))')
                checks[name + '_replay_expected_results'] = rows == [['7 + 8', '15'], ['3 + 9', '12'], ['6 + 7', '13']]
                checks[name + '_verification_outcomes'] = page.locator('#verify .steps > li').count() == 3
                diagnostics = page.locator('#troubleshoot code').all_text_contents()
                checks[name + '_troubleshooting_commands'] = all(
                    command in diagnostics for command in ('~/.local/bin/haejo doctor --check', 'haejo web status --json'))
            else:
                checks[name + '_three_measurements'] = page.locator('main table').count() == 3
                checks[name + '_tables_labelled'] = page.locator('table').evaluate_all(
                    '(items)=>items.every(t=>t.caption&&t.querySelectorAll("th[scope]").length>=4)')
                summary = page.request.get(base + 'assets/benchmark-summary.json').json()['summary']
                text = page.locator('main').inner_text()
                checks[name + '_numbers_match_summary'] = all(f"{summary[arm][key]:,}" in text for arm in ('haejo', 'sky')
                    for key in ('total_input_tokens', 'new_input_tokens', 'output_tokens'))
                checks[name + '_names_the_compared_product'] = 'Codex' in text and 'OAI' not in text
            run_axe(page, name + '_desktop')

            for width in WIDTHS:
                page.set_viewport_size({'width': width, 'height': 844})
                checks[f'{name}_no_overflow_{width}'] = page.evaluate('document.documentElement.scrollWidth<=innerWidth')
            page.set_viewport_size({'width': 390, 'height': 844})
            button, nav = page.locator('.menu-button'), page.locator('#nav')
            checks[name + '_mobile_menu_collapsed'] = button.is_visible() and not nav.is_visible()
            checks[name + '_mobile_header_fits'] = page.locator('.header').bounding_box()['height'] <= 72
            button.click()
            checks[name + '_mobile_menu_opens'] = nav.is_visible() and button.get_attribute('aria-expanded') == 'true'
            run_axe(page, name + '_mobile_menu')
            page.keyboard.press('Escape')
            checks[name + '_mobile_menu_escape'] = not nav.is_visible() and button.evaluate('(e)=>e===document.activeElement')
            checks[name + '_mobile_touch_targets'] = page.locator('button:visible, .button:visible').evaluate_all(
                '(items)=>items.every(e=>e.getBoundingClientRect().height>=44)')
            checks[name + '_mobile_body_text_size'] = page.locator('main p:visible').evaluate_all(
                '(items)=>items.every(e=>e.closest(".scene")||parseFloat(getComputedStyle(e).fontSize)>=13)')
            page.screenshot(path=str(output / f'{name}-mobile.png'), full_page=True)
            page.set_viewport_size({'width': 1440, 'height': 900})
            checks[name + '_desktop_menu_inline'] = nav.is_visible() and not button.is_visible()
            page.screenshot(path=str(output / f'{name}-desktop.png'), full_page=True)
            page.emulate_media(reduced_motion='reduce')
            checks[name + '_reduced_motion'] = page.evaluate(
                'getComputedStyle(document.documentElement).scrollBehavior==="auto"&&[...document.querySelectorAll("*")].every(e=>["none",""].includes(getComputedStyle(e).animationName))')
            if home:
                still = context.new_page()
                still.emulate_media(reduced_motion='reduce')
                still.goto(base + path, wait_until='networkidle')
                checks[name + '_reduced_motion_clip_still'] = still.locator('#direct .scene video').evaluate('(e)=>e.paused&&!e.autoplay&&e.currentTime===0')
                still.close()
            page.emulate_media(reduced_motion='no-preference')
            checks[name + '_no_browser_storage'] = page.evaluate('localStorage.length===0&&sessionStorage.length===0&&document.cookie===""')
            page.close()

        shapes = []
        for path in (PAGES['ko'], PAGES['en']):
            page = context.new_page()
            page.goto(base + path, wait_until='networkidle')
            shapes.append(page.evaluate('''() => [...document.querySelectorAll('main *:not(h1 small):not(.haejo-word)')].map(e => e.tagName + '.' + e.className).join('|')
                + [...document.querySelectorAll('img, source')].map(e => (e.getAttribute('src') || e.getAttribute('srcset')).replace(/\\.(ko|en)\\./, '.').replace(/^\\.\\.\\//, '')).join('|')'''))
            page.close()
        checks['ko_en_same_structure'] = shapes[0] == shapes[1]
        checks['no_external_requests'] = all(urlsplit(item).netloc == origin.netloc for item in requests)
        checks['no_script_or_console_errors'] = not errors
        context.close()

        nojs = browser.new_context(java_script_enabled=False, reduced_motion='reduce',
                                   viewport={'width': 390, 'height': 844})
        heading_exposed = '''heading => {
            const box = heading.getBoundingClientRect(), header = document.querySelector('.header').getBoundingClientRect();
            return box.top >= Math.max(0, header.bottom) && box.bottom <= innerHeight;
        }'''
        for lang in ('ko', 'en'):
            fallback = nojs.new_page()
            fallback.goto(base + PAGES[lang], wait_until='networkidle')
            key = f'{lang}_nojs_'
            checks[key + 'navigation_visible'] = fallback.locator('.nav-links a').first.is_visible() and not fallback.locator('.menu-button').is_visible()
            checks[key + 'download_present'] = fallback.locator(f'#install a[href="{DMG}"]').is_visible()
            checks[key + 'copy_hidden'] = fallback.locator('[data-copy]:visible').count() == 0
            checks[key + 'task_prompts_visible'] = all(fallback.locator(f'#task-{task}-prompt').is_visible() for task in TASKS)
            checks[key + 'video_controls'] = all(
                fallback.locator(selector).evaluate('(e)=>e.controls&&!e.autoplay&&e.paused')
                for selector in ('.film video', '#direct .scene video'))
            fallback.locator('#film details.film-summary summary').press('Enter')
            checks[key + 'film_text_opens'] = fallback.locator('#film details.film-summary').get_attribute('open') is not None
            fallback.locator('.faq-list summary').first.press('Enter')
            checks[key + 'faq_works'] = fallback.locator('.faq-list details').first.get_attribute('open') is not None
            checks[key + 'no_overflow'] = fallback.evaluate('document.documentElement.scrollWidth<=innerWidth')
            fallback.locator('.nav-links a[href="#tasks"]').press('Enter')
            checks[key + 'task_heading_exposed'] = fallback.locator('#tasks h2').evaluate(heading_exposed)
            fallback.screenshot(path=str(output / f'{lang}-nojs-home.png'))
            fallback.locator('.nav-side a[href="guide/"]').press('Enter')
            fallback.wait_for_url(base + PAGES[lang + '_guide'])
            checks[key + 'guide_navigation_visible'] = fallback.locator('.nav-links a').first.is_visible()
            fallback.locator('.nav-links a[href="#repeat"]').press('Enter')
            checks[key + 'guide_anchor_works'] = urlsplit(fallback.url).fragment == 'repeat'
            checks[key + 'replay_heading_exposed'] = fallback.locator('#repeat h2').evaluate(heading_exposed)
            fallback.screenshot(path=str(output / f'{lang}-nojs-guide.png'))
            checks[key + 'guide_copy_hidden'] = fallback.locator('[data-copy]:visible').count() == 0
            checks[key + 'guide_prompts_visible'] = all(
                fallback.locator(f'#prompt-{task}').is_visible() for task in (*TASKS, 'replay'))
            checks[key + 'guide_no_overflow'] = fallback.evaluate('document.documentElement.scrollWidth<=innerWidth')
            fallback.close()
        nojs.close()
        browser.close()

    report = {'url': url, 'checks': checks, 'errors': errors,
              'axe_version': next(iter(accessibility.values()))['testEngine']['version'] if accessibility else None,
              'axe_violations': {name: value['violations'] for name, value in accessibility.items()}}
    (output / 'qa.json').write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n')
    print(json.dumps({'passed': sum(checks.values()), 'total': len(checks),
                      'failed': [name for name, value in checks.items() if not value],
                      'axe_violations': {name: [x['id'] for x in value['violations']]
                                         for name, value in accessibility.items() if value['violations']}, 'errors': errors},
                     ensure_ascii=False, indent=2))
    return all(checks.values()) and not any(value['violations'] for value in accessibility.values())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--url', default='http://127.0.0.1:8787')
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--axe', type=Path, help='Local axe.min.js; omit to skip automated axe checks')
    parser.add_argument('--browser-executable', help='Optional local Chromium executable for QA')
    args = parser.parse_args()
    passed = audit(args.url, args.output, args.axe.read_text() if args.axe else None, args.browser_executable)
    raise SystemExit(0 if passed else 1)


if __name__ == '__main__':
    main()
