# SPDX-License-Identifier: BSD-2-Clause
# ruff: noqa: E501 - the scripts are JavaScript with long lines, kept as in the browser
"""The in-page scripts of a visit, as Python strings.

Every script is a statement body with its own ``return`` (``Handle.js``); scripts that take arguments read them from
``arguments``. The same script runs in every browser, so the measurements are symmetric. Ported from the old
explorer's probe (SOND), layout map (LAYOUT), CSS rule comparison (CSS_STEG1/2/3) and interaction scripts; the dated
comments say which false finding each detail fixed.
"""

# Waiting for a stable page: elements, resources, text length, readyState
STABLE = """return [document.querySelectorAll('*').length, performance.getEntriesByType('resource').length,
        document.body ? document.body.innerText.length : 0, document.readyState]"""

# The mobile step's settling (2026-12-15): images in the viewport still loading, a fingerprint of what is shown (the
# chosen sources of images in view, the page height, the element count), readyState, and whether the marker set
# before the switch survived (a page that reloads itself on the resize loses it; 2026-12-14: bcbsm.com)
MOBILE_MARK = "window.__webparityMobile = 1; return true"
MOBILE_SETTLE = r"""
const vw = innerWidth, vh = innerHeight;
let pending = 0, h = 0, n = 0;
for (const img of document.images) {
  const r = img.getBoundingClientRect();
  if (r.width === 0 || r.height === 0 || r.bottom < 0 || r.top > vh || r.right < 0 || r.left > vw) continue;
  if (!img.complete) pending++;
  const src = img.currentSrc || img.src || '';
  for (let i = 0; i < src.length; i++) h = (h * 31 + src.charCodeAt(i)) | 0;
  if (++n >= 300) break;
}
const doc = document.documentElement;
return [pending, n + ':' + h + ':' + (doc ? doc.scrollHeight : 0) + ':' + document.getElementsByTagName('*').length,
        document.readyState, window.__webparityMobile === 1];
"""

# The page probe: the same script in every browser. Cheap: no getComputedStyle over the whole page.
PROBE = r"""
const cs = Array.from(document.querySelectorAll('canvas'));
const txt = document.body ? document.body.innerText : '';
// Text in <option> is not counted (2026-11-08): Chromium includes it in innerText, Ladybird does not (option has
// display: none) - it gave less-content on school portals. Only options the browser itself considers visible are subtracted,
// and only in a select that is rendered (2026-11-22: a 0 px wide select with 249 options on newton.se, whose text innerText
// leaves out in both browsers, took 2,520 characters off a 3,734-character page - Ladybird got 0).
const shownSelect = sel => { const r = sel.getBoundingClientRect(); return r.width > 0 && r.height > 0 && (typeof sel.checkVisibility !== 'function' || sel.checkVisibility()); };
const optText = Array.from(document.querySelectorAll('select')).filter(shownSelect).flatMap(sel => Array.from(sel.options)).slice(0, 5000).reduce((s, o) => s + (getComputedStyle(o).display !== 'none' ? o.textContent.trim().length + 1 : 0), 0);
const R = performance.getEntriesByType('resource');
const per = {};
for (const x of R) per[x.initiatorType || 'other'] = (per[x.initiatorType || 'other'] || 0) + 1;
// New Relic: only /jserrors/ are error reports - bam.nr-data.net/rum, /connect and /events are ordinary metrics (2026-11-08)
// Bugsnag: only notify.bugsnag.com, sessions.bugsnag.com counts page views; Datadog: only /api/v2/logs, /api/v2/rum is
// batched metrics sent more often on a slower page (2026-11-26). Sentry envelopes can also hold sessions and
// transactions, which the URL does not tell apart.
const ERROR_REPORT = /sentry\.io|ingest\.sentry|\/api\/\d+\/envelope|notify\.bugsnag|browser-intake-[a-z0-9-]*datadoghq[^/]*\/api\/v2\/logs|rollbar\.com\/api|\/jserrors\//;
// Error texts a page shows to its users (English and Swedish variants)
const ERROR_TEXT = /something went wrong|an error (has )?occurred|ett fel (har )?uppstod|ett fel har uppstått|något gick fel|oops[!,.]|unsupported browser|browser (is )?not supported|update your browser|upgrade your browser|uppdatera din webbläsare|din webbläsare stöds inte|please enable javascript|aktivera javascript|application error: a client-side exception|minified react error/gi;
// Cookie banners (English and Swedish words)
const COOKIE = /cookie|kakor|samtycke|consent|gdpr|personuppgifter/i;
const visible = e => { const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0; };
const box = r => [Math.round(r.left), Math.round(r.top), Math.round(r.width), Math.round(r.height)];
const inView = r => r.width >= 100 && r.height >= 80 && r.bottom > 0 && r.right > 0 && r.top < innerHeight && r.left < innerWidth;
const roots = ['#root', '#__next', '#app', '#___gatsby', '[ng-version]'].map(q => document.querySelector(q)).filter(Boolean);
const de = document.documentElement;
const iframes = [];
for (const f of document.querySelectorAll('iframe')) {
  const r = f.getBoundingClientRect(); if (!inView(r)) continue;
  let same = false, el = null, tx = null;
  try { const d = f.contentDocument; if (d) { same = true; el = d.querySelectorAll('*').length; tx = d.body ? d.body.innerText.length : 0; } } catch (e) {}
  let src = ''; try { const u = new URL(f.src, location.href); src = (u.host + u.pathname).slice(0, 80); } catch (e) {}
  iframes.push({box: box(r), src, same_origin: same, elements: el, text: tx});
  if (iframes.length >= 10) break;
}
const canvases = cs.map(c => c.getBoundingClientRect()).filter(inView).slice(0, 10).map(box);
const videos = Array.from(document.querySelectorAll('video')).map(v => v.getBoundingClientRect()).filter(inView).slice(0, 5).map(box);
const hash = s => { let h = 5381; for (let i = 0; i < s.length; i++) h = ((h * 33) ^ s.charCodeAt(i)) >>> 0; return h.toString(36); };
const css = {}, cssKnown = {}; let cssCross = 0;
// The same sheet twice (same address or same text) counts once (2026-11-22: a booking widget inserted its three sheets
// twice in Chromium only, which doubled the reference's count)
const seenSheets = new Set();
for (const s of Array.from(document.styleSheets)) {
  let n = null; try { n = s.cssRules.length; } catch (e) { cssCross++; continue; }
  let k; if (s.href) { try { const u = new URL(s.href); k = u.host + u.pathname; } catch (e) { k = s.href.slice(0, 120); } }
  else { const t = s.ownerNode ? s.ownerNode.textContent || '' : ''; k = 'inline:' + t.length + ':' + hash(t); }
  const id = (s.href || k) + '|' + (s.media ? s.media.mediaText : '');
  if (seenSheets.has(id)) continue;
  seenSheets.add(id);
  css[k] = (css[k] || 0) + n;
  // Rules Ladybird drops for known reasons (2026-11-09), counted at the top level like cssRules.length: View Transitions
  // pseudo-classes (only apply during a transition, which cannot start in Ladybird), @starting-style (#14121), :-webkit-any()
  // and ::-webkit-scrollbar (Chromium only; Firefox drops :-webkit-any too)
  for (const r of s.cssRules) { const t = r.cssText || '';
    const o = /:active-view-transition/.test(t) ? 'view-transitions' : /^@starting-style/.test(t) ? '#14121' : /:-webkit-any\(/.test(t) ? '-webkit-any' : /::-webkit-scrollbar/.test(t) ? '-webkit-scrollbar' : null;
    if (o) { cssKnown[k] = cssKnown[k] || {}; cssKnown[k][o] = (cssKnown[k][o] || 0) + 1; } }
}
const fixed = new Map();
for (let gx = 1; gx < 6; gx++) for (let gy = 1; gy < 6; gy++) {
  for (const e of document.elementsFromPoint(innerWidth * gx / 6, innerHeight * gy / 6)) {
    if (fixed.has(e) || e === de || e === document.body) continue;
    const p = getComputedStyle(e).position;
    if (p === 'fixed' || p === 'sticky') { fixed.set(e, 1); }
  }
}
const large = [];
for (const e of fixed.keys()) {
  const r = e.getBoundingClientRect(); const area = Math.max(0, Math.min(r.right, innerWidth) - Math.max(r.left, 0)) * Math.max(0, Math.min(r.bottom, innerHeight) - Math.max(r.top, 0));
  if (area < 0.15 * innerWidth * innerHeight) continue;
  const t = (e.innerText || '').slice(0, 600);
  large.push({box: box(r), share: Math.round(100 * area / (innerWidth * innerHeight)), cookie: COOKIE.test(t) || COOKIE.test(e.id + ' ' + e.className), text: t.slice(0, 80)});
  if (large.length >= 6) break;
}
let zero = 0, off = 0, textNodes = 0; const zeroEx = [], offEx = [];
const tw = document.createTreeWalker(document.body || de, NodeFilter.SHOW_TEXT);
const seen = new Set();
for (let n = tw.nextNode(); n && textNodes < 5000; n = tw.nextNode()) {
  const t = n.nodeValue.trim(); if (t.length < 20) continue;
  const e = n.parentElement; if (!e || seen.has(e)) continue; seen.add(e); textNodes++;
  if (e.closest('script,style,noscript,template,svg,select,option')) continue;
  const rs = e.getClientRects(); if (!rs.length) continue;
  const r = e.getBoundingClientRect();
  if (r.width === 0 || r.height === 0) { zero++; if (zeroEx.length < 5) zeroEx.push(t.slice(0, 40)); }
  else if (r.right + scrollX < -5 || r.bottom + scrollY < -5) { off++; if (offEx.length < 5) offEx.push(t.slice(0, 40)); }
}
const fontKey = f => `${f.family.replace(/["']/g, '')} ${f.weight === 'auto' ? 'normal' : f.weight} ${f.style === 'auto' ? 'normal' : f.style}`;
const errFam = document.fonts ? Array.from(document.fonts).filter(f => f.status === 'error').map(f => f.family.replace(/["']/g, '').trim()) : [];
const fontSrc = {};
for (const s of Array.from(document.styleSheets)) { let rr; try { rr = s.cssRules; } catch (e) { continue; }
  for (const r of rr) if (r.type === 5) { const fam = (r.style.getPropertyValue('font-family') || '').replace(/["']/g, '').trim();
    if (errFam.includes(fam) && !fontSrc[fam]) fontSrc[fam] = (r.style.getPropertyValue('src') || '').slice(0, 300); } }
// Internal links (2026-11-09): subpage candidates - visible links to the same host, not files, login, checkout or search
// (English and Swedish path words)
const internal = [], seenI = new Set();
for (const a of document.links) {
  let u; try { u = new URL(a.href); } catch (e) { continue; }
  if (u.hostname !== location.hostname || !/^https?:$/.test(u.protocol)) continue;
  const p = u.pathname; if (p === '/' || p === location.pathname) continue;
  if (/\.(pdf|jpe?g|png|gif|svg|webp|zip|docx?|xlsx?|pptx?|mp4|mp3|xml|json|ics|txt|rss)$/i.test(p)) continue;
  if (/log-?in|logga-?in|logout|sign-?in|konto|account|kassa|checkout|cart|varukorg|admin|search|\/sok\b|print|feed/i.test(p + u.search)) continue;
  const r = a.getBoundingClientRect(); if (r.width < 1 || r.height < 1) continue;
  const k = (u.origin + p).slice(0, 300); if (seenI.has(k)) continue; seenI.add(k); internal.push(k);
  if (internal.length >= 150) break;
}
// Template (2026-11-09): the WordPress or Shopify theme - sites with the same theme have the same page templates
const template = (() => { const h = document.documentElement.innerHTML.slice(0, 400000);
  const wp = h.match(/\/wp-content\/themes\/([\w-]{2,40})\//); if (wp) return 'wp:' + wp[1].toLowerCase();
  try { if (window.Shopify && Shopify.theme && Shopify.theme.name) return 'shopify:' + String(Shopify.theme.name).toLowerCase().replace(/[^a-z0-9-]+/g, '-').slice(0, 40); } catch (e) {}
  return null; })();
const linkDomains = new Set();
for (const a of document.links) { try { const h = new URL(a.href).hostname; if (h && h !== location.hostname) linkDomains.add(h); } catch (e) {} if (linkDomains.size >= 60) break; }
// The same address fetched again and again by the top document (#14392: a stylesheet importing itself). Resource Timing is
// per document, so 30 iframes each fetching a player stylesheet once do not count (2026-11-17); data: URLs are not entries.
const counts = {};
for (const x of R) counts[x.name] = (counts[x.name] || 0) + 1;
// A lazy image with neither src nor srcset (2026-11-23: the file is in a <picture>'s <source>, maklarhuset.se and others)
// is complete by the spec before it is requested - Ladybird and Firefox say so, Chromium doesn't - not broken
// 2026-12-02: also src="" (a lazy <picture> whose <source> isn't fetched yet: complete is true by the spec, as in
// Firefox), and the header-only 1x1 GIF placeholder without an image block, which Firefox rejects too
const unrequested = i => (i.loading === 'lazy' && !i.getAttribute('src') && !i.hasAttribute('srcset'))
    || /^data:image\/gif;base64,R0lGODlhAQABAAAAADs=?$/.test(i.currentSrc || i.src);
const repeated = Object.entries(counts).filter(([u, n]) => n >= 20).sort((a, b) => b[1] - a[1]).slice(0, 5).map(([u, n]) => [u.slice(0, 2000), n]);
// 2026-11-25: a plain XML document (an API answer sent as application/xhtml+xml): the root is neither HTML nor SVG
const xmlRoot = !!document.documentElement && !['http://www.w3.org/1999/xhtml', 'http://www.w3.org/2000/svg'].includes(document.documentElement.namespaceURI);
return {title: document.title.slice(0, 80), url: location.href.slice(0, 300), content_type: document.contentType, xml_root: xmlRoot, elements: document.querySelectorAll('*').length,
        text: Math.max(0, txt.length - optText), canvas: cs.length, canvas_visible: canvases.length,
        resources: per, resources_total: R.length, resource_list: R.slice(0, 500).map(x => x.name.slice(0, 300)), resource_types: R.slice(0, 500).map(x => x.initiatorType || ''),
        // 2026-12-02: the transfer and encoded body sizes tell a repeated entry that was fetched again from one served
        // from the memory cache (Ladybird and Firefox make an entry per element that uses a cached file, Chromium one)
        resource_fetched: R.slice(0, 500).map(x => (x.transferSize || 0) > 0 && (x.encodedBodySize || 0) > 0),
        repeated,
        error_reports: R.filter(x => ERROR_REPORT.test(x.name)).length,
        broken_images: Array.from(document.images).filter(i => i.complete && i.naturalWidth === 0 && (i.currentSrc || i.src) && visible(i) && !unrequested(i)).length,
        font_errors: document.fonts ? Array.from(document.fonts).filter(f => f.status === 'error').length : null,
        font_error_names: document.fonts ? Array.from(document.fonts).filter(f => f.status === 'error').slice(0, 5).map(f => `${f.family} ${f.weight} ${f.style}`) : [],
        // Errors without a replacement (2026-11-08): a failing font does not count when another @font-face with the same
        // family, weight and style loaded (two rules for an icon font, the first with a relative path that gives 404).
        // All failing and loaded fonts (2026-11-08): font errors count only when the reference loaded the same font - otherwise
        // it is the site's 404 that Ladybird reaches because a fontconfig alias is missing (Chromium finds the font locally).
        // fontKey: Ladybird reports a missing weight/style descriptor as 'auto', Chromium and Firefox as 'normal' (2026-11-22:
        // a loaded replacement face didn't count as the same face, so font-replaced became font-error:eot)
        font_errors_all: document.fonts ? Array.from(document.fonts).filter(f => f.status === 'error').slice(0, 40).map(fontKey) : [],
        fonts_loaded: document.fonts ? Array.from(document.fonts).filter(f => f.status === 'loaded').slice(0, 60).map(fontKey) : [],
        font_errors_unreplaced: document.fonts ? (() => { const fs = Array.from(document.fonts), k = fontKey;
          const ok = new Set(fs.filter(f => f.status === 'loaded').map(k)); return fs.filter(f => f.status === 'error' && !ok.has(k(f))).length; })() : null,
        // visibility (2026-11-17): a video player with two video elements in the same place hides the one it does not use -
        // in Ladybird the MSE element stayed at readyState 0 while the mp4 element played
        video_stalled: Array.from(document.querySelectorAll('video')).filter(v => (v.currentSrc || v.src || v.querySelector('source')) && v.readyState === 0 && visible(v) && getComputedStyle(v).visibility !== 'hidden').length,
        video_total: document.querySelectorAll('video').length,
        overflow: Math.max(0, de.scrollWidth - de.clientWidth), height: de.scrollHeight,
        // The viewport's overflow-x (2026-11-10): html's, or body's when html has visible - hidden/clip cannot be scrolled by the user
        viewport_overflow_x: (() => { const h = getComputedStyle(document.documentElement), b = document.body && getComputedStyle(document.body); return h.overflowX !== 'visible' ? h.overflowX : (b ? b.overflowX : 'visible'); })(),
        error_texts: Array.from(new Set((txt.match(ERROR_TEXT) || []).map(t => t.toLowerCase()))).slice(0, 5),
        empty_root: roots.length > 0 && roots.every(e => e.innerHTML.trim().length < 50),
        links: document.links.length, images: document.images.length,
        iframes, canvases, videos, css, css_known: cssKnown, css_cross_origin: cssCross, large_fixed: large,
        zero_size: zero, zero_size_examples: zeroEx, off_page: off, off_page_examples: offEx,
        net_error_page: document.querySelectorAll('*').length < 120 && document.body ? ((document.body.innerText.match(/\bERR_[A-Z0-9_]{4,}\b/) || [])[0] || null) : null,
        scroll_lock: (() => { const ov = e => e ? getComputedStyle(e).overflowY : ''; return /hidden|clip/.test(ov(document.documentElement) + ' ' + ov(document.body)) && document.documentElement.scrollHeight <= innerHeight + 2; })(),
        // <object> without data but with content (2026-11-21: theme cards inside <object> for links in links) - Ladybird does
        // not show the fallback content (PR #15190); counted to see how common it is
        objects_without_data: Array.from(document.querySelectorAll('object')).filter(o => !(o.getAttribute('data') || '').trim() && o.children.length).length,
        // Scripts and stylesheets as elements in the final DOM (2026-11-21): missing-resources ignores what Chromium's preload
        // scanner fetched but the page then removed (consent scripts)
        // Not scripts a consent manager blocked with a non-JS type (2026-12-01: OneTrust's text/plain HubSpot scripts on
        // manpowergroup.se - Chromium's preload scanner fetches them from the source before the type changes, but no
        // browser runs them, so they are no missing resources)
        dom_resources: Array.from(new Set(Array.from(document.querySelectorAll('script[src], link[href]')).filter(e => e.tagName !== 'SCRIPT' || !e.type || /^(module|(text|application)\/(x-)?(java|ecma)script)$/i.test(e.type.trim())).map(e => e.src || e.href).filter(u => /^https?:/.test(u)))).slice(0, 400),
        // Hosts the top document itself fetched scripts from (2026-11-21: a weather widget in an iframe loads Bootstrap from a CDN
        // without jQuery - the exception has the CDN's host, not the iframe's, and was counted as the page's own)
        top_script_hosts: Array.from(new Set(performance.getEntriesByType('resource').filter(e => e.initiatorType === 'script').map(e => { try { return new URL(e.name).hostname; } catch (e) { return ''; } }).concat(Array.from(document.scripts).map(s => { try { return s.src ? new URL(s.src).hostname : ''; } catch (e) { return ''; } })).filter(Boolean))).slice(0, 200),
        frame_hosts: Array.from(new Set(Array.from(document.querySelectorAll('iframe')).filter(f => { try { return !f.contentDocument; } catch (e) { return true; } }).map(f => { try { return new URL(f.src, location.href).hostname; } catch (e) { return ''; } }).filter(Boolean))).slice(0, 20),
        font_sources: fontSrc, font_error_families: Array.from(new Set(errFam)).slice(0, 8), link_domains: Array.from(linkDomains), internal_links: internal, template,
        user_agent: navigator.userAgent, dpr: devicePixelRatio, viewport: [innerWidth, innerHeight]};
"""

# The layout map (2026-11-09, "compare elements instead of pixels"): position, size and computed display for up to 4,000
# elements in document order, with a key that is the same in every browser (a path of tag, stable id or first class, and
# the ordinal among siblings with the same tag and class). The layout detector pairs them up and points out the element
# where a difference starts. Does not descend into svg, iframes, script/style, elements with display: none, maps or
# carousels.
# Row: [key, parent index, x, y, w, h, display, position, float, own text length, font size, "children:text prefix",
#       hidden by content-visibility, content-visibility: auto, an input's type (2026-11-22),
#       clips its overflow (overflow hidden or clip in either axis, 2026-11-25)]
LAYOUT = r"""
const MAX = 4000, out = [], REPLACED = /^(IMG|SVG|VIDEO|IFRAME|INPUT|BUTTON|SELECT|TEXTAREA|CANVAS|OBJECT|EMBED|AUDIO|PROGRESS|METER)$/;
// SOURCE, TRACK, PARAM (2026-11-24): never painted unless styled; Ladybird gives an empty inline <source> in a <picture>
// a line-high box where Chromium and Firefox give 0 x 0 (musikisyd's magazine cover, layout:extra), with no visible effect.
const SKIP = /^(SCRIPT|STYLE|NOSCRIPT|TEMPLATE|LINK|META|HEAD|TITLE|BR|WBR|SOURCE|TRACK|PARAM)$/;
const CAROUSEL = ['flickity-viewport', 'slick-list', 'swiper-wrapper', 'splide__track', 'owl-stage-outer', 'glide__track', 'carousel-inner', 'slideshow', 'n2-ss-slider-1', 'et_pb_slides', 'uk-slideshow-items', 'uk-slider-items', 'slideshow-container',
                  'wpmslider-viewport',
                  // 2026-12-01 (mobile-layout:extra:block>none≠block, 37 sites, nearly all a different slide shown): flexslider,
                  // bxSlider, Nivo, LayerSlider, Master Slider, Serious Slider, WOW Slider, and themes' own sliders
                  'flex-viewport', 'bx-viewport', 'nivoSlider', 'ls-inner', 'ms-container', 'seriousslider-inner', 'wslide-slides',
                  'carousel-track', 'slider__container', 'gx-slider', 'slider-inner', 'featured-slider',
                  // (mobile-layout:missing:block>block≠none, the same carousels the other way round) Avada's Fusion
                  // Slider, Unslider, Muse's slideshow, Beaver Builder's slideshow, rotating banners and top bars
                  'tfs-slider', 'unslider', 'SlideShowContentPanel', 'fl-slideshow-content', 'homepage-rotating-banner-set',
                  'rotate-top-bar'];
// jQuery Cycle marks the slides, not the viewport (2026-11-22: byggnyheter's header)
const CAROUSEL_SLIDE = 'cycle-slide';
const honeypot = b => { const r = b.getBoundingClientRect(); if (r.width > 1 || r.height > 1) return false;
  const s = getComputedStyle(b); return s.position === 'absolute' && s.overflow === 'hidden'; };
const stable = x => x && /^[A-Za-z][\w-]{0,40}$/.test(x) && !/\d{3,}|[0-9a-f]{6,}/i.test(x);
// Images (2026-11-23): 'unloaded', or for an image with candidates (srcset, <picture>) the file it shows - the spec
// lets a browser pick another candidate than sizes asks for, and Chromium takes one it already has (aquaexpert.se: the
// 400x250 crop from the desktop step kept in the mobile step, where Ladybird took the full image of another shape).
// With its natural width, for one file listed as both 1x and 2x (Avada's logos: Chromium takes 2x, Ladybird and
// Firefox 1x, so the logo is twice as large in them).
// Plain images too (2026-11-27): rotating banners and random photos show another file in each browser (teknovation.dk,
// waymarking.com, konferensvarlden.se; Chromium and Firefox differed as well). Only the file there: a natural size that
// differs for the same file (an SVG) is Ladybird's. Blob URLs are random, so only 'blob'.
const imgFile = e => /^blob:/.test(e.currentSrc) ? 'blob' : (e.currentSrc || '').split(/[?#]/)[0].split('/').pop().slice(0, 80);
const imgType = e => !(e.complete && e.naturalWidth) ? 'unloaded'
  : 'src:' + imgFile(e) + ((e.srcset || (e.parentElement && e.parentElement.tagName === 'PICTURE')) ? ' ' + e.naturalWidth : '');
if (!document.body) return [];
const sx = scrollX, sy = scrollY;
const stack = [[document.body, '', -1]];
while (stack.length && out.length < MAX) {
  const [e, pk, pi] = stack.pop();
  const tag = e.tagName.toUpperCase();
  const i = out.length;
  const r = e.getBoundingClientRect(), c = getComputedStyle(e);
  let text = 0, fp = '';
  for (const n of e.childNodes) if (n.nodeType === 3) { const t = n.nodeValue.trim(); if (t) { text += t.length; if (fp.length < 12) fp += t.slice(0, 12 - fp.length); } }
  // 1 when the element is under content-visibility: hidden (a closed <details>, hidden=until-found, 2026-11-09) -
  // checkVisibility() is false for them, but not for display: none (those are skipped below anyway).
  // contentVisibilityAuto (2026-11-10): also content Chromium skips under content-visibility: auto off screen (sections got
  // placeholder height in Chromium but full height in Ladybird). cva: the element itself has auto.
  const hidden = c.display !== 'none' && typeof e.checkVisibility === 'function' && !e.checkVisibility({contentVisibilityAuto: true}) ? 1 : 0;
  const cva = c.contentVisibility === 'auto' ? 1 : 0;
  out.push([pk, pi, Math.round(r.left + sx), Math.round(r.top + sy), Math.round(r.width), Math.round(r.height), c.display, c.position, c.cssFloat,
           text, parseFloat(c.fontSize) || 16, e.childElementCount + ':' + fp.replace(/\s+/g, ' '), hidden, cva,
           tag === 'INPUT' ? (e.type || '') : tag === 'IMG' ? imgType(e) : '',
           /hidden|clip/.test(c.overflowX + ' ' + c.overflowY) ? 1 : 0]);
  // Maps (2026-11-18): Google Maps and Leaflet put the tiles into the DOM in the order they load, so "tile 7" is a different
  // tile in each browser (positions differed by multiples of 256 px - 2/3 of layout:position:block>block). The map is
  // compared, not the tiles in it.
  // Carousels (2026-11-22): sliders that advance on a timer show a different slide in each browser (Flickity on
  // umarellrestaurant.se swapped between two visits) - the carousel's viewport is compared, not the slides in it.
  if (c.display === 'none' || tag === 'SVG' || tag === 'IFRAME' || REPLACED.test(tag)
      || (e.classList && (e.classList.contains('gm-style') || e.classList.contains('leaflet-map-pane')
          || CAROUSEL.some(k => e.classList.contains(k))
          || (e.firstElementChild && e.firstElementChild.classList.contains(CAROUSEL_SLIDE))
          || tag === 'RS-SLIDES'  // Slider Revolution's own element (mbwines.se)
          || tag === 'SR7-CONTENT'  // Slider Revolution 7 (skilltryck.se, styrkelyft.se, 2026-12-01)
          // Divi's gallery in slider mode (lecreadot.se: an auto slider, another image mid-transition in each browser)
          || (e.classList.contains('et_pb_gallery_items') && e.parentElement && e.parentElement.classList.contains('et_pb_slider'))))) continue;
  const counter = {}, children = [];
  for (const b of e.children) {
    const t = b.tagName.toUpperCase(); if (SKIP.test(t)) continue;
    // Anti-spam honeypots (2026-11-23: WPForms puts its 1 x 1 px absolutely positioned fields with overflow: hidden at a
    // random place among the real ones on every load, so "field 2" was a different field in each browser): not compared,
    // and not counted, so the real siblings keep their keys
    if (honeypot(b)) continue;
    const id = b.getAttribute('id'), cl = (b.getAttribute('class') || '').trim().split(/\s+/)[0];
    const sig = t.toLowerCase() + (stable(id) ? '#' + id : stable(cl) ? '.' + cl : '');
    counter[sig] = (counter[sig] || 0) + 1;
    children.push([b, pk + '/' + sig + ':' + counter[sig], i]);
  }
  for (let k = children.length - 1; k >= 0; k--) stack.push(children[k]);
}
out[0][0] = 'body';
return out;
"""

# Dropped CSS declarations (2026-11-09): step 1 gives a checksum per style rule (the properties and the function names in
# the values, except those that only serialize differently: rgb, calc, var ...); step 2 fetches properties and values for
# the rules that differ; step 3 asks Ladybird directly for properties missing from its list (shorthands, aliases).
CSS_COMMON = r"""
const NOISE = /^(rgba?|hsla?|hwb|lab|lch|oklab|oklch|color|color-mix|calc|min|max|clamp|var|url|local|format|attr|env)$/i;
const hash = s => { let h = 5381; for (let i = 0; i < s.length; i++) h = ((h * 33) ^ s.charCodeAt(i)) >>> 0; return h.toString(36); };
const rules = [];
const walk = (rr, k, d) => { if (d > 6) return; for (const r of rr) { if (rules.length >= 20000) return;
  if (r.selectorText && r.style) rules.push([k + '|' + r.selectorText, r]);      // not @page (empty selectorText, print only)
  if (r.cssRules && r.cssRules.length) walk(r.cssRules, k + (r.conditionText ? '@' + r.conditionText : r.name ? '@' + r.name : '@'), d + 1); } };
for (const s of Array.from(document.styleSheets)) { let rr; try { rr = s.cssRules; } catch (e) { continue; }
  let k; if (s.href) { try { const u = new URL(s.href); k = u.host + u.pathname; } catch (e) { k = s.href.slice(0, 120); } }
  else { const t = s.ownerNode ? s.ownerNode.textContent || '' : ''; k = 'inline:' + t.length + ':' + hash(t); }
  walk(rr, k, 0); }
const seen = {};
const key = sel => { seen[sel] = (seen[sel] || 0) + 1; return hash(sel) + '.' + seen[sel]; };
const funcs = v => (v.match(/[-\w]+(?=\()/g) || []).filter(f => !NOISE.test(f)).join(',');
"""
CSS_STEP1 = (
    CSS_COMMON
    + r"""
const out = {};
for (const [sel, r] of rules) { const p = Array.from(r.style).sort(); out[key(sel)] = hash(p.map(x => x + ':' + funcs(r.style.getPropertyValue(x))).join(';')); }
return out;
"""
)
CSS_STEP2 = (
    CSS_COMMON
    + r"""
const want = new Set(arguments[0]), out = {};
for (const [sel, r] of rules) { const k = key(sel); if (!want.has(k)) continue;
  const p = {}; for (const x of Array.from(r.style)) p[x] = r.style.getPropertyValue(x).slice(0, 120);
  out[k] = {sel: sel.slice(-100), p}; }
return out;
"""
)
CSS_STEP3 = (
    CSS_COMMON
    + r"""
const want = {}; for (const [k, p] of arguments[0]) (want[k] = want[k] || []).push(p);
const out = {};
for (const [sel, r] of rules) { const k = key(sel); if (!want[k]) continue; out[k] = {}; for (const p of want[k]) out[k][p] = r.style.getPropertyValue(p); }
return out;
"""
)
CSS_SUPPORTS = "return arguments[0].map(p => CSS.supports(p, 'initial'))"

# Scrolling: one screen down, and the state [scrollY, scrollHeight, elements, resources]. Resources are distinct URLs
# (2026-11-26: Chromium adds an entry for every <img> that loads a URL already loaded, Ladybird one per URL - a page
# with repeated GIFs grew by 14 entries in Chromium and 3 in Ladybird with every image loaded in both)
SCROLL_STATE = (
    "return [Math.round(scrollY), document.documentElement.scrollHeight, document.querySelectorAll('*').length, "
    "new Set(performance.getEntriesByType('resource').filter(e => e.initiatorType !== 'link').map(e => e.name)).size]"
)
# Instant, not smooth (2026-11-26: with html { scroll-behavior: smooth } each step restarted the animation 350 ms later; on a
# heavy page Ladybird's animation had moved 12 px by then, so the test stopped near the top and reported scroll-lazy-content)
SCROLL_STEP = (
    "window.scrollBy({top: Math.round(innerHeight * 0.9), left: 0, behavior: 'instant'});\n"
    "return [Math.round(scrollY), document.documentElement.scrollHeight, document.querySelectorAll('*').length, "
    "performance.getEntriesByType('resource').length]"
)
# Instant, not smooth (2026-11-21: on sites with scroll-behavior: smooth the reset was still animating when the wheel test
# measured - several sites gave scroll-locked with 0 or negative scrolled distance)
SCROLL_TOP = "window.scrollTo({top: 0, left: 0, behavior: 'instant'}); return 1"
# The wheel test: how far the page and inner elements are scrolled, and the viewport
WHEEL_READ = (
    "let t = Math.round(scrollY); for (const e of document.querySelectorAll('body *')) if (e.scrollTop > 0) t += e.scrollTop; "
    "return [t, document.documentElement.scrollHeight, innerHeight, innerWidth];"
)
VIEWPORT_OVERFLOW_X = (
    "(() => { const h = getComputedStyle(document.documentElement), b = document.body && getComputedStyle(document.body); "
    "return h.overflowX !== 'visible' ? h.overflowX : (b ? b.overflowX : 'visible'); })()"
)
VIEWPORT_OVERFLOW_Y = VIEWPORT_OVERFLOW_X.replace("overflowX", "overflowY")
# Boxes entirely above the page (2026-11-10: a mobile menu at top: -750px): Chromium does not count their width in
# scrollWidth, Ladybird and Firefox do - not Ladybird's bug. [right edge of boxes entirely above, right edge of the others]
# among elements that go past the right edge.
ABOVE = (
    "(() => { const W = document.documentElement.clientWidth; let a = 0, o = 0; for (const e of document.querySelectorAll('body *')) "
    "{ const r = e.getBoundingClientRect(); if (!r.width || r.right <= W + 2) continue; if (r.bottom + scrollY <= 0) a = Math.max(a, r.right); "
    "else o = Math.max(o, r.right); } return [Math.round(a), Math.round(o)]; })()"
)
OVERFLOW = "return Math.max(0, document.documentElement.scrollWidth - document.documentElement.clientWidth)"

# The menu test: the first visible menu button (aria-expanded=false) in the header. No links, no forms.
MENU_FIND = r"""
const C = Array.from(document.querySelectorAll('header button[aria-expanded="false"], nav button[aria-expanded="false"], [role=banner] button[aria-expanded="false"], button[aria-expanded="false"][aria-controls]'));
const b = C.find(e => { const r = e.getBoundingClientRect(); return r.width > 8 && r.height > 8 && r.top >= 0 && r.bottom <= innerHeight && !e.closest('form') && !e.disabled && (e.getAttribute('type') || '').toLowerCase() !== 'submit'; });
if (!b) return null;
b.setAttribute('data-webparity-menu', '1');
// Whether the button reports itself open at any moment from here on (2026-11-26): Radix navigation menus open on hover
// after 200 ms and toggle on click, and Ladybird's WebDriver takes ~280 ms from the pointer move to the click, so the
// hover has opened the menu and the click closes it again; in Chromium the click comes after 30 ms and opens it.
window.__wpMenuOpened = false;
const opened = () => { if (b.getAttribute('aria-expanded') === 'true' || b.getAttribute('data-state') === 'open') window.__wpMenuOpened = true; };
new MutationObserver(opened).observe(b, {attributes: true, attributeFilter: ['aria-expanded', 'data-state']});
const r = b.getBoundingClientRect();
return {label: ((b.getAttribute('aria-label') || b.innerText || '').trim().replace(/\s+/g, ' ')).slice(0, 40), controls: b.getAttribute('aria-controls'),
        center: [Math.round(r.left + r.width / 2), Math.round(r.top + r.height / 2)]};
"""
# Whether the element at the button's center is the button (a click there reaches it), as WebDriver's click would check
MENU_HIT = r"""
const b = document.querySelector('[data-webparity-menu]'); if (!b) return false;
const r = b.getBoundingClientRect(); const e = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
return !!e && (e === b || b.contains(e));
"""
MENU_JS_CLICK = "const b = document.querySelector('[data-webparity-menu]'); if (b) b.click(); return 1"
MENU_READ = r"""
const b = document.querySelector('[data-webparity-menu]');
if (!b) return {gone: true, url: location.href.slice(0, 300)};
const id = b.getAttribute('aria-controls'); const m = id ? document.getElementById(id) : null;
const r = m ? m.getBoundingClientRect() : null;
return {expanded: b.getAttribute('aria-expanded') === 'true', controlled_visible: r ? r.width > 0 && r.height > 0 : null,
        opened_during: !!window.__wpMenuOpened, url: location.href.slice(0, 300)};
"""

NAV_TIMING = (
    "const n = performance.getEntriesByType('navigation')[0]; return n ? "
    "{dcl: Math.round(n.domContentLoadedEventEnd), load: Math.round(n.loadEventEnd)} : null"
)
BODY_TEXT = "return (document.body && document.body.innerText || '').slice(0, 3000)"
COUNTS = "return [document.querySelectorAll('*').length, document.body ? document.body.innerText.length : 0]"
# The doctype is kept so that a reduction of the saved DOM stays in the page's rendering mode (quirks or standards)
OUTER_HTML = (
    "const d = document.doctype; return (d ? '<!DOCTYPE ' + d.name"
    " + (d.publicId ? ' PUBLIC \"' + d.publicId + '\"' : '')"
    " + (d.systemId ? (d.publicId ? '' : ' SYSTEM') + ' \"' + d.systemId + '\"' : '') + '>' : '')"
    " + document.documentElement.outerHTML"
)
# A short busy loop in the page: the renderer process that gets the CPU is the page's own (see measure.cpu)
BUSY = "const t = performance.now(); while (performance.now() - t < 300) {} return 1"
# Frames per second the page reaches over a second (2026-11-26): on pages that keep drawing (GSAP/Lenis loops, Rive,
# canvas) the reference Chromium manages 2-10 frames a second under Xvfb because it rasterizes in its GPU process, whose
# CPU is not counted, while Ladybird and Firefox draw 14-60 in the page's process
FRAME_RATE = (
    "return await new Promise(r => { let n = 0; const t0 = performance.now(); const tick = () => { n++;"
    " if (performance.now() - t0 < 1000) requestAnimationFrame(tick); else r(Math.round(n * 1000 / (performance.now() - t0))); };"
    " requestAnimationFrame(tick); setTimeout(() => r(Math.round(n * 1000 / (performance.now() - t0))), 3000); })"
)
