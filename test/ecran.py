#!/usr/bin/env python3
"""Uses the app on an Android emulator like a person would, takes screenshots and writes what happened.

python3 test/ecran.py <apk> <output directory> [only these steps...]

Each step is independent as far as possible: a failure is written down and the next step starts from the map again.
Only invented data is used: a virtual phone in the center of Toulouse.
"""
import json, os, re, subprocess, sys, time, traceback, uuid
from urllib.parse import quote_plus, urlencode
import xml.etree.ElementTree as ET

PACKAGE = 'app.comaps.fdroid.test'
SPLASH = PACKAGE + '/app.organicmaps.SplashActivity'
HOME = (43.6045, 1.4440)  # Place du Capitole
ROUTE = ('comaps://route?sll=43.6045,1.4440&saddr=Toulouse&dll=43.3990,1.7190'
         '&daddr=Villefranche-de-Lauragais&type=vehicle')  # 35 km with a motorway toll, in one map only

RENDERER = os.environ.get('RENDERER', 'opengl')
APK, OUT, ONLY = sys.argv[1], sys.argv[2], sys.argv[3:]
os.makedirs(OUT, exist_ok=True)
STEPS, REPORT = [], []
counter = 0


class Failed(Exception):
    pass


def adb(*args, timeout=60, binary=False):
    try:
        run = subprocess.run(['adb', *args], capture_output=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return b'' if binary else ''
    return run.stdout if binary else run.stdout.decode('utf-8', 'replace')


def sh(command, timeout=60):
    return adb('shell', command, timeout=timeout)


def log(text):
    print(text, flush=True)


class Node:
    def __init__(self, element):
        get = element.get
        self.id = (get('resource-id') or '').split('/')[-1]
        self.text = (get('text') or '').replace('\u00a0', ' ').replace('\u202f', ' ')
        self.desc = (get('content-desc') or '').replace('\u00a0', ' ').replace('\u202f', ' ')
        self.cls = (get('class') or '').split('.')[-1]
        self.checked = get('checked') == 'true'
        self.enabled = get('enabled') == 'true'
        self.box = tuple(map(int, re.findall(r'-?\d+', get('bounds') or '[0,0][0,0]')))

    @property
    def center(self):
        return (self.box[0] + self.box[2]) // 2, (self.box[1] + self.box[3]) // 2

    def label(self):
        return self.text or self.desc

    def __repr__(self):
        return f'{self.cls}#{self.id} "{self.label()}" {self.box}'


def parse(xml):
    start = xml.find('<?xml')
    end = xml.rfind('</hierarchy>')
    if start < 0 or end < 0:
        return []
    root = ET.fromstring(xml[start:end + len('</hierarchy>')])
    return [Node(e) for e in root.iter('node')]


def screen():
    """What is on the screen. The dump sometimes fails while something moves."""
    for _ in range(4):
        out = sh('uiautomator dump --compressed /sdcard/ui.xml > /dev/null 2>&1; cat /sdcard/ui.xml; rm -f /sdcard/ui.xml')
        nodes = parse(out)
        if nodes:
            return nodes
        time.sleep(1)
    return []


def matches(node, id=None, text=None, part=None):
    if id is not None and node.id != id:
        return False
    if text is not None and node.text != text and node.desc != text:
        return False
    if part is not None and part.lower() not in node.text.lower() and part.lower() not in node.desc.lower():
        return False
    return node.box[2] > node.box[0] and node.box[3] > node.box[1]


def find(nodes=None, **how):
    for node in screen() if nodes is None else nodes:
        if matches(node, **how):
            return node
    return None


def wait(seconds=20, **how):
    end = time.time() + seconds
    while True:
        node = find(**how)
        if node:
            return node
        if time.time() > end:
            raise Failed(f'not on the screen after {seconds} s: {how}; there is: '
                         + ' | '.join(n.label() for n in screen() if n.label())[:700])
        time.sleep(1)


def wait_gone(seconds, **how):
    end = time.time() + seconds
    while find(**how):
        if time.time() > end:
            raise Failed(f'still on the screen after {seconds} s: {how}')
        time.sleep(2)


def tap(node_or_none=None, seconds=20, **how):
    node = node_or_none or wait(seconds, **how)
    sh('input tap %d %d' % node.center)
    time.sleep(1.2)
    return node


def tap_if(**how):
    node = find(**how)
    if node:
        tap(node)
    return node


def scroll(down=True):
    width, height = SIZE
    a, b = int(height * 0.75), int(height * 0.4)
    sh('input swipe %d %d %d %d 400' % (width // 2, a if down else b, width // 2, b if down else a))
    time.sleep(1)


def scroll_to(tries=6, **how):
    for _ in range(tries):
        node = find(**how)
        if node and node.box[1] < SIZE[1] * 0.93:
            return node
        scroll()
    raise Failed(f'not found while scrolling: {how}')


def back(times=1):
    for _ in range(times):
        sh('input keyevent KEYCODE_BACK')
        time.sleep(1)


def shot(name):
    global counter
    counter += 1
    file = f'{counter:02d}-{name}.png'
    data = adb('exec-out', 'screencap', '-p', binary=True)
    if data:
        with open(os.path.join(OUT, file), 'wb') as f:
            f.write(data)
    labels = [repr(n) for n in screen() if n.label() or n.id]
    with open(os.path.join(OUT, f'{counter:02d}-{name}.txt'), 'w') as f:
        f.write('\n'.join(labels))
    return file


def picture():
    """Pixels of the part of the map which is never covered by a panel."""
    raw = adb('exec-out', 'screencap', binary=True)
    if len(raw) < 16:
        return b''
    width, height = int.from_bytes(raw[0:4], 'little'), int.from_bytes(raw[4:8], 'little')
    row = width * 4
    return b''.join(raw[16 + y * row:16 + (y + 1) * row] for y in range(int(height * .22), int(height * .38), 4))


def check_map(when):
    """The map must follow the finger. If it doesn't, writes what each thread of the app is doing."""
    before = picture()
    w, h = SIZE
    if not before:
        return
    sh(f'input swipe {w // 2} {int(h * .30)} {w // 5} {int(h * .36)} 600')
    time.sleep(6)
    after = picture()
    size = min(len(before), len(after)) // 4
    moved = sum(before[i * 4:i * 4 + 3] != after[i * 4:i * 4 + 3] for i in range(0, size, 7)) / max(1, size / 7)
    expect(moved > 0.05, f'the map follows the finger {when} ({moved:.0%} of its points have changed)')
    if moved <= 0.05:
        global counter
        with open(os.path.join(OUT, f'{counter:02d}-threads.txt'), 'w') as f:
            f.write(sh('debuggerd -b $(pidof ' + PACKAGE + ')', timeout=120))


def write(text):
    sh("input text '%s'" % text.replace(' ', '%s'))
    time.sleep(1)


def link(uri):
    sh(f"am start -a android.intent.action.VIEW -d '{uri}' {PACKAGE}")
    time.sleep(3)


def fix(lat, lon, times=2):
    for _ in range(times):
        adb('emu', 'geo', 'fix', f'{lon:.6f}', f'{lat:.6f}', '150', '8')
        time.sleep(1)


def locate(lat, lon):
    """The app must know the position, as after a while outside."""
    for _ in range(3):
        fix(lat, lon, times=3)
        button = find(id='my_position') or find(part='Ma position')
        if not button:
            return
        tap(button)
        fix(lat, lon, times=2)
        dialogs()
        if not find(part='services de localisation'):
            return


def is_alive():
    return bool(sh('pidof ' + PACKAGE).strip())


def note(text):
    REPORT[-1]['notes'].append(text)
    log('   ' + text)


def expect(condition, text):
    note(('OK: ' if condition else 'PROBLEM: ') + text)
    if not condition:
        REPORT[-1]['problems'] += 1


def dialogs():
    """Questions which are not the subject of the test."""
    for _ in range(6):
        nodes = screen()
        for text in ('Accepter', 'Lors de l’utilisation de l’application', "Lorsque vous utilisez l'appli", 'Autoriser', 'Plus tard',
                     'Ne pas optimiser', 'Fermer', 'OK', "J'ai compris"):
            node = find(nodes, text=text)
            if node and node.cls in ('Button', 'TextView', 'AppCompatButton'):
                note(f'dialog closed with "{text}"')
                tap(node)
                break
        else:
            return


def to_map():
    """The map without any panel."""
    for _ in range(8):
        nodes = screen()
        if find(nodes, id='menu_button') and not find(nodes, id='design_bottom_sheet'):
            return
        back()
        top = sh('dumpsys activity activities | grep -m1 -E "topResumedActivity|mResumedActivity"')
        if PACKAGE not in top:
            sh('am start -n ' + SPLASH)
            time.sleep(4)
    dialogs()


def my_trips():
    to_map()
    tap(id='menu_button')
    tap(text='Mes trajets')
    return wait(id='quick_trips_row_home')


def row(id):
    """Title and subtitle of a row of a panel."""
    nodes = screen()
    outer = find(nodes, id=id)
    if not outer:
        raise Failed('no row ' + id)
    return [n.text for n in nodes if n.text and n.box[1] >= outer.box[1] and n.box[3] <= outer.box[3]]


def place_title():
    nodes = screen()
    node = find(nodes, id='tv__title')
    return node.text if node else None


def on_demand(function):
    """To compare a defect with the original CoMaps: not needed for each new APK."""
    if function.__name__ in ONLY:
        STEPS.append(function)
    return function


def step(function):
    STEPS.append(function)
    return function


@step
def premier_demarrage():
    adb('logcat', '-c')
    fix(*HOME)
    sh('am start -n ' + SPLASH)
    time.sleep(8)
    shot('demarrage')
    end = time.time() + 600
    while time.time() < end:
        nodes = screen()
        if find(nodes, id='btn_search') or find(nodes, id='menu_button'):
            break
        button = find(nodes, id='btn_download_resources')
        if button and button.text not in ('Pause',):
            note('download screen: ' + button.text)
            tap(button)
        else:
            tap_if(text='Lors de l’utilisation de l’application')
        fix(*HOME, times=1)
        time.sleep(4)
    dialogs()
    shot('carte')
    expect(find(id='btn_search') is not None, 'the map is displayed')
    if RENDERER == 'opengl':
        # Vulkan has known problems in the emulator, see IsVulkanForbidden() in libs/drape/support_manager.cpp.
        file = f'/data/data/{PACKAGE}/files/settings.ini'
        sh('am force-stop ' + PACKAGE)
        sh(f'echo VulkanForbidden=true >> {file}')
        sh('am start -n ' + SPLASH)
        time.sleep(12)
        dialogs()
    note(f'renderer: {RENDERER}')


@step
def carte_de_la_region():
    to_map()
    fix(*HOME)
    link('geo:43.6045,1.4440?z=15')
    dialogs()
    button = find(id='downloader_button')
    if button:
        note('map to download: ' + ' '.join(n.text for n in screen() if n.id in ('downloader_title', 'downloader_size')))
        tap(button)
        dialogs()
        wait_gone(600, id='downloader_button')
    time.sleep(5)
    shot('toulouse')
    to_map()
    check_map('after the download')


@step
def cout_du_trajet():
    to_map()
    fix(*HOME)
    link(ROUTE)
    dialogs()
    line = wait(120, id='trip_cost_line')
    dialogs()
    shot('itineraire')
    note('cost line: ' + line.label())
    expect('€' in line.label(), 'the cost is in euros')
    expect('Péage' in line.label() or 'péage' in line.label(), 'the toll is mentioned')
    tap(id='trip_cost_line')
    wait(id='trip_cost_total')
    shot('detail-du-cout')
    nodes = screen()
    note('panel: ' + ' | '.join(n.text for n in nodes if n.text))
    before = find(nodes, id='trip_cost_total').text
    tap(id='trip_cost_row_fuel')
    field = next((n for n in screen() if n.cls == 'EditText'), None)
    expect(field is not None, 'the price can be typed')
    if field:
        tap(field)
        sh('input keyevent KEYCODE_MOVE_END')
        sh('input keyevent ' + ' '.join(['KEYCODE_DEL'] * 10))
        write('3.00')
        shot('saisie-du-prix')
        tap(id='button1')
    after = wait(id='trip_cost_total').text
    note(f'total: {before} -> {after} with 3 €/L')
    expect(before != after, 'the total follows the price')
    scroll()
    shot('detail-du-cout-bas')


@step
def outils_d_itineraire():
    back()
    if not find(id='route_tools_routes'):
        to_map()
        link(ROUTE)
        wait(120, id='trip_cost_line')
    shot('outils')
    tap(id='route_tools_routes')
    time.sleep(25)
    shot('choix-de-l-itineraire')
    note('variants: ' + ' | '.join(n.text for n in screen() if n.text))
    back()
    tap(id='route_tools_arrive')
    shot('arriver-a')
    back()
    save = find(id='route_tools_save')
    if save:
        tap(save)
        shot('enregistrer-le-trajet')
        tap(id='button1')
        note('saved: ' + str(find(id='route_tools_save')))
    tap(id='route_tools_reverse')
    time.sleep(12)
    shot('trajet-inverse')


@step
def navigation_seule():
    """Works with the original CoMaps too: does the map still move after a navigation?"""
    for i in range(3):
        to_map()
        locate(*HOME)
        link(ROUTE)
        dialogs()
        for _ in range(3):
            start = find(id='start')
            if not start:
                break
            tap(start)
            dialogs()
            time.sleep(8)
        for k in range(45):
            fix(HOME[0] - k * 0.00025, HOME[1] + k * 0.0003, times=1)
        shot(f'navigation-seule-{i + 1}')
        note('started: ' + str(find(id='start') is None))
        to_map()
        time.sleep(3)
        check_map(f'after navigation {i + 1}')
        shot(f'apres-navigation-seule-{i + 1}')
    sh('settings put system accelerometer_rotation 0; settings put system user_rotation 1')
    time.sleep(3)
    landscape = wait_drawn()
    shot('rotation-seule')
    sh('settings put system user_rotation 0')
    time.sleep(3)
    portrait = wait_drawn()
    note(f'the whole screen is drawn {landscape} s after the first rotation and {portrait} s after the second one')
    to_map()
    check_map('after two rotations')


def pixels(is_wanted):
    """Share of the pixels of the screen, without its borders."""
    raw = adb('exec-out', 'screencap', binary=True)
    if len(raw) < 16:
        return 0
    width, height = int.from_bytes(raw[0:4], 'little'), int.from_bytes(raw[4:8], 'little')
    count = total = 0
    for y in range(int(height * .06), int(height * .85), 2):
        row = raw[16 + y * width * 4:16 + (y + 1) * width * 4]
        for x in range(0, width * 4, 8):
            total += 1
            count += is_wanted(row[x], row[x + 1], row[x + 2])
    return count / max(1, total)


def markers():
    """The blue of the results of a search. The position is of another blue."""
    return pixels(lambda r, g, b: 20 <= r <= 45 and 138 <= g <= 162 and 228 <= b <= 250)


def wait_markers(without, seconds=90):
    """How long it takes, or None."""
    start = time.time()
    while time.time() - start < seconds:
        if markers() > without + .0005:
            return round(time.time() - start)
        time.sleep(1)
    return None


def screen_size(small):
    """
    The map handles one message per image when its images are slow. Without a graphics card there are about 7 images per
    second: marks and rotations are displayed later and later. A screen with 4 times fewer pixels is much faster.
    """
    global SIZE
    if small:
        sh('wm size 540x1200; wm density 210')
    else:
        sh('wm size reset; wm density reset')
    time.sleep(8)
    SIZE = tuple(map(int, re.findall(r'(\d+)x(\d+)', sh('wm size'))[-1]))


def wait_drawn(seconds=120):
    """After a rotation a part of the screen stays black until the map is drawn with its new size."""
    start = time.time()
    while black() > .01:
        if time.time() - start > seconds:
            return None
        time.sleep(2)
    return round(time.time() - start)


def black():
    return pixels(lambda r, g, b: r == g == b == 0)


def drag(dy):
    """Without speed at the end, else the map goes on far away."""
    x, y = SIZE[0] // 2, SIZE[1] // 2
    sh(f'input motionevent DOWN {x} {y}')
    for i in range(1, 9):
        sh(f'input motionevent MOVE {x} {y + dy * i // 8}')
    time.sleep(1)
    sh(f'input motionevent UP {x} {y + dy}')


@on_demand
def rotation_seule():
    """Works with the original CoMaps too: is the whole screen drawn after a rotation?"""
    to_map()
    locate(*HOME)
    link('geo:43.6045,1.4440?z=16')
    to_map()
    sh('settings put system accelerometer_rotation 0')
    for i in range(4):
        if i == 2:
            screen_size(True)
        for name, rotation in (('paysage', 1), ('portrait', 0)):
            sh(f'settings put system user_rotation {rotation}')
            shares = []
            for seconds in (6, 10, 14):
                time.sleep(seconds)
                shares.append(f'{black():.0%}')
            shot(f'rotation-{name}-{i + 1}')
            note(f'{SIZE[0]}x{SIZE[1]} {name} {i + 1}: black part of the screen after 6, 16 and 30 s: ' + ', '.join(shares))
    check_map('after the rotations')
    screen_size(False)


@on_demand
def retard_de_l_affichage():
    """Works with the original CoMaps too: how long do results stay on the map after the end of the search?"""
    for small in (False, True):
        screen_size(small)
        to_map()
        locate(*HOME)
        link('geo:43.6045,1.4440?z=16')
        to_map()
        time.sleep(20)
        without = markers()
        tap(id='btn_search')
        time.sleep(1)
        field = next((n for n in screen() if n.cls in ('EditText', 'AutoCompleteTextView')), None)
        if field:
            tap(field)
        write('Toilettes ')
        time.sleep(5)
        sh('input keyevent KEYCODE_ESCAPE')
        tap(part='sur la carte')
        shown = wait_markers(without)
        time.sleep(10)
        tap_if(id='clear') or back()
        start = time.time()
        while markers() > without + .0005 and time.time() - start < 90:
            time.sleep(1)
        note(f'screen {SIZE[0]}x{SIZE[1]}: results displayed after {shown} s, erased after {time.time() - start:.0f} s')
    screen_size(False)


@on_demand
def recherche_sur_la_carte():
    """Works with the original CoMaps too: are the results of a search marked on the map?"""
    for query in ('Pharmacie', 'Toilettes'):
        to_map()
        link('geo:43.6045,1.4440?z=16')
        to_map()
        without = markers()
        tap(id='btn_search')
        time.sleep(1)
        field = next((n for n in screen() if n.cls in ('EditText', 'AutoCompleteTextView')), None)
        if field:
            tap(field)
        write(query + ' ')
        time.sleep(5)
        sh('input keyevent KEYCODE_ESCAPE')
        button = find(part='sur la carte')
        if not button:
            shot('recherche-sans-bouton')
            raise Failed('no button to display the results on the map')
        tap(button)
        time.sleep(15)
        shot('sur-la-carte-' + query)
        first = markers()
        drag(SIZE[1] // 5)
        time.sleep(12)
        shot('sur-la-carte-plus-loin-' + query)
        note(f'markers: before {without:.3%}, results {first:.3%}, after a move {markers():.3%}')
        # The results are erased.
        tap_if(id='clear') or back()
        to_map()


@step
def navigation():
    to_map()
    locate(*HOME)
    link(ROUTE)
    dialogs()
    wait(120, id='trip_cost_line')
    for _ in range(3):  # The first time, the app offers to start from my position and calculates the route again.
        start = find(id='start')
        if not start:
            break
        tap(start)
        note('after Start: ' + ' | '.join(n.label() for n in screen() if n.label())[:300])
        dialogs()
        time.sleep(8)
    for i in range(12):
        fix(HOME[0] - i * 0.0004, HOME[1] + i * 0.0004, times=1)
    dialogs()
    shot('navigation')
    note('navigation: ' + ' | '.join(n.label() for n in screen() if n.label()))
    # The screen can't be described while the map moves: the panel is opened without looking.
    sh(f'input swipe {SIZE[0] // 2} {int(SIZE[1] * .875)} {SIZE[0] // 2} {int(SIZE[1] * .45)} 300')
    time.sleep(3)
    shot('navigation-panneau')
    note('panel: ' + ' | '.join(n.label() for n in screen() if n.label()))
    tap_if(id='stop')
    time.sleep(2)
    dialogs()
    shot('apres-la-navigation')
    to_map()
    check_map('after the navigation')
    shot('carte-apres-la-navigation')


@step
def mes_trajets():
    my_trips()
    shot('mes-trajets')
    time.sleep(130)  # The app doesn't use a position which is older than 2 minutes: it must wait for a new one.
    tap(id='quick_trips_row_home')
    shot('definir-maison')
    tap(text='Ma position actuelle')
    shot('position-demandee')
    fix(*HOME, times=4)  # The app refuses an old position.
    dialogs()
    my_trips()
    shot('mes-trajets-avec-maison')
    note('Home: ' + ' / '.join(row('quick_trips_row_home')))
    expect('Appuyez pour définir' not in ' '.join(row('quick_trips_row_home')), 'Home is defined')
    note('panel: ' + ' | '.join(n.text for n in screen() if n.text))


def open_place(query):
    """Searches a place and opens the first result."""
    to_map()
    tap(id='btn_search')
    time.sleep(1)
    field = next((n for n in screen() if n.cls in ('EditText', 'AutoCompleteTextView')), None)
    if field:
        tap(field)
    write(query)
    time.sleep(5)
    sh('input keyevent KEYCODE_ESCAPE')
    results = [n for n in screen() if n.id == 'title']
    if not results:
        shot('recherche-' + re.sub(r'\W+', '-', query))
        raise Failed('no result for ' + query)
    tap(results[0])
    time.sleep(3)
    title = place_title()
    note(f'"{query}" -> page "{title}"')
    return title


@step
def derniers_lieux():
    titles = []
    for query in ('Pharmacie', 'Restaurant', 'Parking', 'Toilettes'):
        try:
            titles.append(open_place(query + ' '))
        except Failed as e:
            note('PROBLEM: ' + str(e)[:300])
    shot('fiche')
    back()
    my_trips()
    note('row: ' + ' / '.join(row('quick_trips_row_recent')))
    tap(id='quick_trips_row_recent')
    wait(id='recent_places_switch')
    shot('derniers-lieux')
    names = [n.text for n in screen() if n.id == 'quick_trips_row_title']
    note('list: ' + ' | '.join(names))
    expect(all((t or '').startswith(n) for n, t in zip(names, reversed(titles))), 'the last opened places are first')
    for i in range(min(len(names), len(titles))):
        if i > 0:
            my_trips()
            tap(id='quick_trips_row_recent')
        rows = [n for n in screen() if n.id == 'quick_trips_row_title']
        wanted = names[i] if i == 0 else next((r.text for r in rows if r.text == names[i]), None)
        if wanted is None:
            expect(False, f'"{names[i]}" is not in the list anymore')
            continue
        tap(next(r for r in rows if r.text == wanted))
        time.sleep(4)
        title = place_title() or ''
        expect(title.startswith(wanted), f'"{wanted}" opens the page "{title}"')
        if i == 0:
            shot('fiche-rouverte')
        back()


@step
def categorie_epinglee():
    screen_size(True)
    try:
        pinned_category()
    finally:
        screen_size(False)


def pinned_category():
    to_map()
    link('geo:43.6045,1.4440?z=16')
    to_map()
    shot('avant-l-epingle')
    without = markers()
    my_trips()
    scroll_to(id='quick_trips_row_pinned')
    tap(id='quick_trips_row_pinned')
    shot('choix-de-la-categorie')
    tap(text='Toilettes')
    time.sleep(1)
    to_map()
    seconds = [wait_markers(without)]
    shot('toilettes-epinglees')
    drag(SIZE[1] // 5)
    time.sleep(15)
    shot('toilettes-epinglees-plus-loin')
    moved = markers()
    sh('input keyevent KEYCODE_HOME')
    time.sleep(4)
    sh('am start -n ' + SPLASH)
    time.sleep(10)  # Android first displays an old picture of the app.
    seconds.append(wait_markers(without))
    shot('toilettes-epinglees-au-retour')
    expect(None not in seconds and moved > without + .0005, f'the pinned places are marked on the map after {seconds[0]} s,'
           f' after a move and {seconds[1]} s (+10) after a while in the background')
    my_trips()
    scroll_to(id='quick_trips_row_pinned')
    tap(id='quick_trips_row_pinned')
    tap(text='Aucune')
    time.sleep(1)
    to_map()
    time.sleep(15)
    expect(markers() < without + .0005, 'they disappear when nothing is pinned')
    my_trips()
    scroll_to(id='quick_trips_row_pinned')
    tap(id='quick_trips_row_pinned')
    tap(text='Toilettes')
    time.sleep(1)
    to_map()
    expect(find(id='quick_trips_chip_pinned') is not None, 'the pinned category has its button on the map')
    try:
        open_place('Pharmacie ')
        back(2)
    except Failed as e:
        note('PROBLEM: ' + str(e)[:300])
    to_map()
    time.sleep(4)
    shot('epingle-apres-une-recherche')


def add_contact():
    base = 'content://com.android.contacts/'
    sh(f'content insert --uri {base}raw_contacts --bind account_type:n: --bind account_name:n:')
    ids = re.findall(r'_id=(\d+)', sh(f'content query --uri {base}raw_contacts --projection _id'))
    if not ids:
        raise Failed('the contact was not created')
    data = f"content insert --uri {base}data --bind raw_contact_id:i:{ids[-1]} --bind mimetype:s:vnd.android.cursor.item/"
    sh(data + "name --bind data1:s:'Camille Essai'")
    sh(data + "postal-address_v2 --bind data2:i:1 --bind data1:s:'1 Place du Capitole, 31000 Toulouse, France' "
       "--bind data4:s:'1 Place du Capitole' --bind data7:s:'Toulouse' --bind data9:s:'31000' --bind data10:s:'France'")


@step
def adresse_d_un_contact():
    add_contact()
    my_trips()
    scroll_to(id='quick_trips_row_contact')
    tap(id='quick_trips_row_contact')
    time.sleep(4)
    shot('contacts')
    tap(part='Camille Essai', seconds=20)
    time.sleep(6)
    shot('adresse-du-contact')
    field = next((n for n in screen() if n.cls in ('EditText', 'AutoCompleteTextView')), None)
    note('search: ' + (field.text if field else 'no field'))
    expect(field is not None and '1 Place du Capitole, 31000 Toulouse' in field.text, 'the address is searched')
    results = [n.text for n in screen() if n.id == 'title']
    note('results: ' + ' | '.join(results[:6]))
    expect(bool(results), 'there is a result')
    to_map()


@step
def sauvegarde():
    to_map()
    tap(id='menu_button')
    tap(text='Paramètres')
    tap(scroll_to(text='Gestion des données'))
    shot('gestion-des-donnees')
    tap(scroll_to(part='Sauvegarder les'))
    scroll_to(text='Exporter dans un fichier')
    shot('reglages-de-sauvegarde')
    tap(text='Exporter dans un fichier')
    time.sleep(3)
    shot('choix-du-fichier')
    save = find(text='ENREGISTRER') or find(text='Enregistrer') or find(text='SAVE') or find(text='Save') or find(id='button1')
    if not save:
        raise Failed('no button to save the file')
    tap(save)
    time.sleep(3)
    shot('exporte')
    file = sh('ls /sdcard/Download/ /sdcard/Documents/ | grep comaps').strip()
    note('file: ' + file)
    expect('comaps' in file, 'the file exists')
    content = sh('cat /sdcard/Download/comaps*.txt /sdcard/Documents/comaps*.txt 2> /dev/null')
    note('content: ' + content.replace('\n', ' ; ')[:900])
    expect(content.strip().endswith('end'), 'the file is complete')
    tap(scroll_to(text='Restaurer depuis un fichier'))
    time.sleep(3)
    shot('choix-de-la-sauvegarde')
    chosen = next((n for n in screen() if n.id == 'title' and n.text.startswith('comaps-')), None)
    if not chosen:
        raise Failed('the file is not offered')
    tap(chosen)
    time.sleep(3)
    shot('restaurer')
    note('question: ' + ' | '.join(n.text for n in screen() if n.text))
    tap(text='Restaurer')
    time.sleep(1)
    shot('restaure')
    my_trips()
    expect('Appuyez pour définir' not in ' '.join(row('quick_trips_row_home')), 'Home is still there after the restoration')


def backup_of_another_phone():
    now = str(int(time.time() * 1000))

    def place(name, lat, lon):
        return urlencode({'v': 1, 'name': name, 'details': '', 'lat': lat, 'lon': lon})

    # The order of the stops is deliberately bad.
    points = [place('Toulouse', 43.6045, 1.4440), place('Muret', 43.4610, 1.3260), place('Blagnac', 43.6360, 1.3900),
              place('Villefranche-de-Lauragais', 43.3990, 1.7190), place('Portet-sur-Garonne', 43.5230, 1.4060)]
    # No road leaves the second point of this one.
    dead_end = [place('Toulouse', 43.6045, 1.4440), place('Impasse', 43.5230, 1.4060), place('Muret', 43.4610, 1.3260)]
    trips = '\n'.join(urlencode([('v', 1), ('id', str(uuid.uuid4())), ('name', name), ('router', 'Vehicle'),
                                 ('time', now)] + [('p', p) for p in points])
                      for name, points in (('Tournée', points), ('Sans issue', dead_end)))
    vehicles = '\n'.join(urlencode({'v': 1, 'id': id, 'name': name, 'fuel': fuel, 'urban': u, 'road': r, 'motorway': m,
                                    'tank': 45, 'toll': 'CAR', 'wear': 0.0})
                         for id, name, fuel, u, r, m in (('a', 'Clio', 'SP98', 6.5, 5.0, 6.0),
                                                         ('b', 'Zoé', 'ELECTRIC', 13.0, 15.0, 22.0)))
    values = {'quick_trips/home': ('s', place('Rue de Metz, Toulouse', 43.6000, 1.4470)),
              'quick_trips/work': ('s', place('Université Capitole', 43.6060, 1.4370)),
              'quick_trips/trips': ('s', trips), 'trip_cost/vehicles': ('s', vehicles),
              'trip_cost/selected_vehicle': ('s', 'a'), 'trip_cost/fuel_price_SP98': ('s', '1.999'),
              'trip_cost/fuel_price_time_SP98': ('l', now), 'trip_cost/passengers': ('i', 2)}
    lines = [f'{key}={kind}:{quote_plus(value if isinstance(value, str) else str(value))}'
             for key, (kind, value) in values.items()]
    return '\n'.join(['comaps-trips-backup 1', 'time=' + now, *lines, 'end', ''])


def open_backup_settings():
    to_map()
    tap(id='menu_button')
    tap(text='Paramètres')
    tap(scroll_to(text='Gestion des données'))
    tap(scroll_to(part='Sauvegarder les'))


@step
def restauration_d_un_autre_telephone():
    file = os.path.join(OUT, 'autre-telephone.txt')
    with open(file, 'w') as f:
        f.write(backup_of_another_phone())
    adb('push', file, '/sdcard/Download/autre-telephone.txt')
    with open(os.path.join(OUT, 'pas-une-sauvegarde.txt'), 'w') as f:
        f.write('hello\n')
    adb('push', os.path.join(OUT, 'pas-une-sauvegarde.txt'), '/sdcard/Download/pas-une-sauvegarde.txt')
    sh('am broadcast -a android.intent.action.MEDIA_SCANNER_SCAN_FILE -d file:///sdcard/Download/autre-telephone.txt')
    for name in ('pas-une-sauvegarde', 'autre-telephone'):
        open_backup_settings()
        tap(scroll_to(text='Restaurer depuis un fichier'))
        time.sleep(3)
        chosen = next((n for n in screen() if n.id == 'title' and n.text.startswith(name)), None)
        if not chosen:
            shot('fichier-absent')
            raise Failed(name + ' is not offered')
        tap(chosen)
        time.sleep(3)
        shot('restaurer-' + name)
        note('question: ' + ' | '.join(n.text for n in screen() if n.text))
        tap(id='button1')
        time.sleep(1)
    screen_size(True)
    try:
        favourite_trips()
    finally:
        screen_size(False)


def favourite_trips():
    my_trips()
    shot('mes-trajets-restaures')
    note('panel: ' + ' | '.join(n.text for n in screen() if n.text))
    tap(scroll_to(text='Tournée'))
    dialogs()
    wait(150, id='trip_cost_line')
    dialogs()
    time.sleep(8)
    shot('trajet-avec-etapes')
    note('before: ' + ' | '.join(n.text for n in screen() if n.text)[:400])
    optimize = find(id='route_tools_optimize')
    expect(optimize is not None, 'the order of the stops can be optimized')
    if optimize:
        x, y = optimize.center
        sh('input tap %d %d' % (min(x, SIZE[0] - 30), y))
        time.sleep(15)
        shot('etapes-optimisees')
        note('after: ' + ' | '.join(n.text for n in screen() if n.text)[:400])
    to_map()
    my_trips()
    tap(scroll_to(text='Sans issue'))
    wait(60, part='Impossible de créer')
    tap(text='Annuler')
    time.sleep(3)
    shot('trajet-sans-issue')
    expect(find(part='Utilisez la recherche ou tapez') is None, 'the destination, which is known, is not asked again')
    to_map()


@step
def prix_des_stations():
    to_map()
    fix(*HOME)
    my_trips()
    tap(scroll_to(id='quick_trips_row_fuel'))
    time.sleep(2)
    shot('consentement')
    note('question: ' + ' | '.join(n.text for n in screen() if n.text)[:600])
    tap_if(text='Autoriser')
    fix(*HOME, times=3)
    time.sleep(12)
    shot('stations')
    nodes = screen()
    note('stations: ' + ' | '.join(n.text for n in nodes if n.text)[:900])
    expect(any(n.id == 'fuel_prices_station_price' for n in nodes), 'real prices are displayed')
    more = find(nodes, id='fuel_prices_station_more')
    if more:
        tap(more)
        shot('options-d-une-station')
        tap_if(text='Utiliser ce prix pour le coût du trajet')
        time.sleep(1)
        shot('prix-utilise')
    back()


@step
def voiture_garee():
    to_map()
    fix(43.6030, 1.4460, times=3)
    my_trips()
    tap(id='quick_trips_row_parked')
    fix(43.6030, 1.4460, times=4)
    dialogs()
    to_map()
    shot('voiture-garee')
    expect(find(id='quick_trips_chip_parked') is not None, 'the parked car has its button on the map')
    my_trips()
    note('row: ' + ' / '.join(row('quick_trips_row_parked')))
    back()
    note('shortcuts: ' + ' | '.join(re.findall(r'shortLabel=([^,]+)', sh('dumpsys shortcut ' + PACKAGE))))


@step
def paysage_nuit_et_retour():
    to_map()
    sh('settings put system accelerometer_rotation 0; settings put system user_rotation 1')
    time.sleep(3)
    wait_drawn()
    shot('paysage')
    my_trips()
    shot('mes-trajets-paysage')
    back()
    link(ROUTE)
    wait(120, id='trip_cost_line')
    time.sleep(5)
    shot('itineraire-paysage')
    sh('settings put system user_rotation 0')
    time.sleep(3)
    wait_drawn()
    shot('itineraire-apres-rotation')
    to_map()
    check_map('after two rotations')
    sh('am force-stop ' + PACKAGE)
    sh('am start -n ' + SPLASH)
    time.sleep(10)
    dialogs()
    shot('apres-un-redemarrage')
    expect(find(id='quick_trips_chip_home') is not None, 'the Home button is on the map after a restart')


def crashes(text):
    found = []
    lines = text.splitlines()
    for i, line in enumerate(lines):
        if re.search(r'FATAL EXCEPTION|Fatal signal|ANR in ' + re.escape(PACKAGE) + r'|CHECK\(|ASSERT', line):
            found.append('\n'.join(lines[i:i + 45]))
    return found


def own_errors(text):
    """Errors which the added code has caught: the user sees nothing, but something doesn't work."""
    tags = 'QuickTrip|TripCost|Route[TA]|RouteTools|RecentPlace|Pinned|Fuel|TripsBackup|TripInfo|VoiceMute|Parking|Contact'
    # The test itself gives a file which is not a backup.
    return [l for l in text.splitlines()
            if re.search(r' [EWF] (?:\w*)(?:' + tags + r')\w*\s*:', l) and 'NOT_A_BACKUP' not in l][:60]


def speak_french():
    adb('root')  # Also to create a contact
    adb('wait-for-device')
    sh('setprop persist.sys.locale fr-FR; setprop sys.boot_completed 0; stop; sleep 2; start')
    end = time.time() + 240
    while time.time() < end and sh('getprop sys.boot_completed').strip() != '1':
        time.sleep(3)
    time.sleep(15)
    sh('input keyevent KEYCODE_WAKEUP; wm dismiss-keyguard')
    sh('cmd location set-location-enabled false; sleep 2; cmd location set-location-enabled true; sleep 5')
    fix(*HOME, times=3)
    log('location: ' + sh('cmd location is-location-enabled').strip())
    log('language: ' + sh('getprop persist.sys.locale').strip() + ', ' + sh("dumpsys activity | grep -m1 -oE 'mGlobalConfig.{0,120}'").strip())


def main():
    global SIZE
    speak_french()
    log(adb('install', '-r', '-g', APK, timeout=600))
    for command in ('settings put global window_animation_scale 0', 'settings put global transition_animation_scale 0',
                    'settings put global animator_duration_scale 0', 'svc wifi enable',
                    'settings put secure location_mode 3', 'cmd location set-location-enabled true',
                    'settings put secure show_ime_with_hard_keyboard 0'):
        sh(command)
    SIZE = tuple(map(int, re.findall(r'(\d+)x(\d+)', sh('wm size'))[-1]))
    log(f'screen {SIZE}, Android {sh("getprop ro.build.version.release").strip()}')
    everything = ''
    for function in STEPS:
        name = function.__name__
        if ONLY and name not in ONLY and name not in ('premier_demarrage', 'carte_de_la_region'):
            continue
        log(f'== {name}')
        REPORT.append({'step': name, 'notes': [], 'problems': 0, 'crashes': [], 'errors': []})
        try:
            function()
        except Failed as e:
            expect(False, str(e))
            shot('echec-' + name)
        except Exception:
            expect(False, traceback.format_exc()[-900:])
            shot('echec-' + name)
        text = adb('logcat', '-d', '-v', 'threadtime', timeout=120)
        adb('logcat', '-c')
        everything += f'\n######## {name}\n{text}'
        REPORT[-1]['crashes'] = crashes(text)
        REPORT[-1]['errors'] = own_errors(text)
        for crash in REPORT[-1]['crashes']:
            log('CRASH\n' + crash)
        for error in REPORT[-1]['errors']:
            log('LOGGED ERROR ' + error)
        if not is_alive():
            sh('am start -n ' + SPLASH)
            time.sleep(8)
    with open(os.path.join(OUT, 'logcat.txt'), 'w') as f:
        f.write(everything)
    with open(os.path.join(OUT, 'resultat.json'), 'w') as f:
        json.dump(REPORT, f, ensure_ascii=False, indent=1)
    lines = ['| Étape | Problèmes | Plantages | Erreurs notées |', '|---|---|---|---|']
    for r in REPORT:
        lines.append(f"| {r['step']} | {r['problems']} | {len(r['crashes'])} | {len(r['errors'])} |")
    summary = '\n'.join(lines)
    log(summary)
    if os.environ.get('GITHUB_STEP_SUMMARY'):
        with open(os.environ['GITHUB_STEP_SUMMARY'], 'a') as f:
            f.write(summary + '\n')
    bad = sum(r['problems'] + len(r['crashes']) for r in REPORT)
    sys.exit(1 if bad else 0)


if __name__ == '__main__':
    main()
