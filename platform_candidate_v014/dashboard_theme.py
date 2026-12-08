"""Dashboard look for the platform desktop: palette, fonts, ttk styles, cards and the pipeline stepper.
Direction: graphite console — near-black canvas, hairline rounded panels, one violet accent, mono for code and ids.
Presentation only — no workflow state is read or written here except what render() passes in."""
import sys
import tkinter as tk
from tkinter import ttk, font as tkfont
from . import bundled_fonts
from . import theme_shapes as shapes

BG = '#0D0E11'             # window canvas
HEADER = '#0A0B0D'         # top bar
CARD = '#16171B'           # panels
RAISED = '#22242A'         # neutral buttons, pending steps
FIELD = '#0F1013'          # inputs
BORDER = '#2A2C34'         # hairlines
BORDER_STRONG = '#3B3E48'
INK = '#ECEDF0'            # primary text
SOFT = '#C5C8D0'           # long-form text
MUTED = '#9BA1AE'          # captions
FAINT = '#7F8594'          # indices, separators in text
OFF = '#5D6271'            # disabled text
ACCENT = '#7352F6'         # primary button fill
ACCENT_HOVER = '#795AF7'
ACCENT_DARK = '#5F3FE0'
ACCENT_INK = '#A995FF'     # accent text on dark surfaces
ACCENT_BG = '#1E1A33'
OK, OK_BG = '#3DD68C', '#11261C'
WARN, WARN_BG = '#F2B544', '#2A2110'
ERR, ERR_BG = '#FF7A7A', '#2D1618'
ON_ACCENT = '#FFFFFF'
# tone -> (text, fill, outline); used by the state badge, the status strip and the highlighted step
TONES = {'idle': (MUTED, RAISED, BORDER_STRONG), 'accent': (ACCENT_INK, ACCENT_BG, '#3A2F6B'), 'ok': (OK, OK_BG, '#1D4A35'),
         'warn': (WARN, WARN_BG, '#55431C'), 'err': (ERR, ERR_BG, '#5A2A2D')}

STEPS = {'ko': ('검사', '승인과 저장', '내보내기'), 'en': ('Inspect', 'Approve and save', 'Export')}
# state -> (completed step count, step index that needs attention or None); saving and rechecking belong to the second step
PROGRESS = {None: (0, None), 'REVIEW_REQUIRED': (1, None), 'APPROVED': (1, None), 'SAVED_PENDING_RECHECK': (1, None),
            'READY_STATIC_EXPORT': (2, None), 'EXPORTED': (3, None), 'REJECTED': (1, 1), 'RECHECK_FAILED': (1, 1),
            'UNKNOWN_RECOVERY_REQUIRED': (1, 1), 'RECOVERY_FAILED': (1, 1), 'RECOVERED_CANDIDATE_QUARANTINED': (1, 1),
            'RECOVERED_UNCONFIRMED': (1, 1)}
# The Engine says which calls a job accepts and which comes next (Engine.review); this only folds the less used ones under Details.
STEP_BUTTONS = ('approve', 'apply', 'verify', 'export', 'recover', 'reject')
MORE_ACTIONS = {'SAVED_PENDING_RECHECK': ('recover',), 'READY_STATIC_EXPORT': ('verify', 'recover'), 'EXPORTED': ('verify', 'recover')}


def tone(state):
    """Tone name of a ledger state for the badge and the status strip."""
    if state in (None, ''):
        return 'idle'
    if state in ('EXPORTED', 'READY_STATIC_EXPORT'):
        return 'ok'
    if state in ('RECOVERY_FAILED', 'UNKNOWN_RECOVERY_REQUIRED', 'RECHECK_FAILED', 'RECOVERED_UNCONFIRMED'):
        return 'err'
    if state in ('REJECTED', 'RECOVERED_CANDIDATE_QUARANTINED'):
        return 'warn'
    return 'accent'


def _resolves(root, family):
    """True when Tk maps the name to that very family. The family list is not asked: on macOS it is cached, and a list
    read before the registration stays stale until the event loop runs, while lookups by name already succeed."""
    try:
        return tkfont.Font(root=root, family=family, size=-12).actual('family').lower() == family.lower()
    except tk.TclError:
        return False


def _fonts(root):
    """Type scale in design pixels; the bundled families are used when Tk resolves them, the system fonts otherwise."""
    bundled_fonts.register()
    default, fixed = tkfont.nametofont('TkDefaultFont', root=root), tkfont.nametofont('TkFixedFont', root=root)
    sans = bundled_fonts.SANS if _resolves(root, bundled_fonts.SANS) else default.cget('family')
    mono = bundled_fonts.MONO if _resolves(root, bundled_fonts.MONO) else fixed.cget('family')
    own_heavy = _resolves(root, bundled_fonts.SANS_HEAVY)  # Windows lists the SemiBold face as its own family; macOS reaches it as the family's bold

    # Sizes are pixels (negative in Tk). macOS scales logical pixels itself; elsewhere `tk scaling` carries the display
    # scale, 4/3 pixels per point at 96 dpi, so the same design size grows with a 150% display.
    scale = 1.0 if sys.platform == 'darwin' else float(root.tk.call('tk', 'scaling')) * 0.75

    def size(pixels):
        return -max(round(pixels * scale), 8)

    def heavy(pixels):
        return (bundled_fonts.SANS_HEAVY, size(pixels)) if own_heavy else (sans, size(pixels), 'bold')

    fonts = {'base': (sans, size(14)), 'small': (sans, size(13)), 'title': heavy(14), 'brand': heavy(16), 'action': heavy(20),
             'badge': heavy(12), 'mono': (mono, size(13)), 'index': (mono, size(12))}
    for name, key in (('TkDefaultFont', 'base'), ('TkMenuFont', 'base'), ('TkCaptionFont', 'base'), ('TkTooltipFont', 'small'),
                      ('TkHeadingFont', 'base'), ('TkTextFont', 'mono'), ('TkFixedFont', 'mono')):
        tkfont.nametofont(name, root=root).configure(family=fonts[key][0], size=fonts[key][1])
    return fonts


def _styles(root, fonts):
    style = ttk.Style(root)
    style.theme_use('clam')
    tiles = fonts['tiles'] = {}  # Tk drops an image once its Python object is collected, so they live with the fonts

    def box(name, radius, fill, edge, back, side=None, **more):
        side = side or 2 * radius + 4
        tiles[name] = shapes.tile(root, side, side, radius, fill, edge, back, **more)
        return tiles[name]

    def wrap(tile, inner):
        return [(tile, {'sticky': 'nsew', 'children': [(inner + '.padding', {'sticky': 'nsew', 'children': [(inner + '.label', {'sticky': 'nsew'})]})]})]

    style.configure('.', background=BG, foreground=INK, font=fonts['base'], bordercolor=BORDER, focuscolor=ACCENT, troughcolor=CARD,
                    fieldbackground=FIELD, insertcolor=INK, selectbackground=ACCENT, selectforeground=ON_ACCENT)
    style.map('.', foreground=[('disabled', OFF)])
    # Panels sit on the canvas; everything inside them sits on CARD.
    style.element_create('Panel.tile', 'image', box('panel', 12, CARD, BORDER, BG), border=13, padding=0, sticky='nsew')
    style.element_create('PanelOn.tile', 'image', box('panel_on', 12, CARD, ACCENT, BG, line=1.4), border=13, padding=0, sticky='nsew')
    style.layout('Panel.TFrame', [('Panel.tile', {'sticky': 'nsew'})])
    style.layout('Active.Panel.TFrame', [('PanelOn.tile', {'sticky': 'nsew'})])
    style.configure('Panel.TFrame', background=CARD)
    style.configure('Card.TFrame', background=CARD)
    for name, extra in (('Card.TLabel', {}), ('Muted.Card.TLabel', {'foreground': MUTED, 'font': fonts['small']}),
                        ('Title.Card.TLabel', {'font': fonts['title']}), ('Action.Card.TLabel', {'font': fonts['action']}),
                        ('Caps.Card.TLabel', {'foreground': MUTED, 'font': fonts['badge']}),
                        ('Step.Card.TLabel', {'foreground': ACCENT_INK, 'font': fonts['badge']}),
                        ('Index.Card.TLabel', {'foreground': FAINT, 'font': fonts['index']})):
        style.configure(name, background=CARD, **extra)
    style.configure('TLabelframe', background=BG, bordercolor=BORDER, lightcolor=BORDER, darkcolor=BORDER)
    style.configure('TLabelframe.Label', background=BG, foreground=MUTED, font=fonts['small'])
    # Buttons
    style.element_create('Button.tile', 'image', box('button', 7, RAISED, BORDER_STRONG, CARD),
                         ('disabled', box('button_off', 7, '#1A1B20', BORDER, CARD)), ('pressed', box('button_down', 7, '#1B1D22', BORDER_STRONG, CARD)),
                         ('active', box('button_over', 7, '#2B2E36', '#4B4F5B', CARD)), ('focus', box('button_focus', 7, RAISED, ACCENT_INK, CARD)),
                         border=8, padding=0, sticky='nsew')
    style.element_create('Primary.tile', 'image', box('primary', 7, ACCENT, ACCENT, CARD),
                         ('disabled', box('primary_off', 7, '#2A2542', '#2A2542', CARD)), ('pressed', box('primary_down', 7, ACCENT_DARK, ACCENT_DARK, CARD)),
                         ('active', box('primary_over', 7, ACCENT_HOVER, ACCENT_HOVER, CARD)), ('focus', box('primary_focus', 7, ACCENT, '#D9D1FF', CARD, line=1.4)),
                         border=8, padding=0, sticky='nsew')
    style.layout('TButton', wrap('Button.tile', 'Button'))
    style.layout('Primary.TButton', wrap('Primary.tile', 'Button'))
    style.layout('Link.TButton', [('Button.padding', {'sticky': 'nsew', 'children': [('Button.label', {'sticky': 'nsew'})]})])
    style.configure('TButton', background=CARD, foreground=INK, padding=(14, 7), anchor='center', borderwidth=0, width=-7)
    style.map('TButton', foreground=[('disabled', OFF)])
    style.configure('Primary.TButton', foreground=ON_ACCENT, font=fonts['title'])
    style.map('Primary.TButton', foreground=[('disabled', '#8A84A8')])
    style.configure('Danger.TButton', foreground=ERR)
    style.map('Danger.TButton', foreground=[('disabled', OFF)])
    style.configure('Icon.TButton', padding=(8, 7), width=2)
    style.configure('Link.TButton', foreground=ACCENT_INK, padding=(0, 2), anchor='w', width=-1, font=fonts['small'])
    style.map('Link.TButton', foreground=[('pressed', INK), ('active', '#CDC2FF'), ('focus', '#CDC2FF')])
    # A link has no tile, so clam's light hover/pressed fill would show through; keep the surface colour in every state.
    style.map('Link.TButton', background=[(state, CARD) for state in ('disabled', 'pressed', 'active', 'focus', '!disabled')])
    style.configure('Header.Link.TButton', background=HEADER)  # same link look, painted on the top bar
    style.map('Header.Link.TButton', background=[(state, HEADER) for state in ('disabled', 'pressed', 'active', 'focus', '!disabled')])
    # Entries and comboboxes share one field tile.
    style.element_create('Field.tile', 'image', box('field', 7, FIELD, BORDER, CARD),
                         ('focus', box('field_on', 7, FIELD, ACCENT, CARD)), border=8, padding=0, sticky='nsew')
    tiles['chevron'] = shapes.tile(root, 16, 16, 0, FIELD, FIELD, FIELD, strokes=shapes.CHEVRON, ink=MUTED)
    style.element_create('Chevron.downarrow', 'image', tiles['chevron'], width=28, sticky='')
    style.layout('TEntry', [('Field.tile', {'sticky': 'nsew', 'children': [('Entry.padding', {'sticky': 'nsew', 'children': [('Entry.textarea', {'sticky': 'nsew'})]})]})])
    style.configure('TEntry', background=CARD, foreground=INK, padding=(10, 7), insertwidth=1)
    style.layout('TCombobox', [('Field.tile', {'sticky': 'nsew', 'children': [('Chevron.downarrow', {'side': 'right', 'sticky': ''}),
                                                                             ('Combobox.padding', {'sticky': 'nsew', 'children': [('Combobox.textarea', {'sticky': 'nsew'})]})]})])
    style.configure('TCombobox', background=CARD, foreground=INK, padding=(10, 6, 0, 6), selectbackground=FIELD, selectforeground=INK)
    style.map('TCombobox', foreground=[('disabled', OFF), ('readonly', INK)], fieldbackground=[('readonly', FIELD)],
              selectbackground=[('readonly', FIELD)], selectforeground=[('readonly', INK)])
    style.configure('ComboboxPopdownFrame', background=FIELD, bordercolor=BORDER_STRONG, lightcolor=FIELD, darkcolor=FIELD, relief='solid', borderwidth=1)
    for option, value in (('background', FIELD), ('foreground', INK), ('selectBackground', ACCENT), ('selectForeground', ON_ACCENT),
                          ('font', fonts['mono']), ('borderWidth', 0), ('highlightThickness', 0), ('relief', 'flat')):
        root.option_add('*TCombobox*Listbox.' + option, value)
    # Check indicator
    edges = [(FIELD, BORDER_STRONG, {}), (FIELD, ACCENT_INK, {}), (ACCENT, ACCENT, {'strokes': shapes.CHECK, 'ink': ON_ACCENT}),
             (ACCENT, '#D9D1FF', {'strokes': shapes.CHECK, 'ink': ON_ACCENT, 'line': 1.4})]
    off, off_focus, marked, marked_focus = tiles['Check'] = tuple(shapes.tile(root, 16, 16, 4, fill, edge, CARD, **more) for fill, edge, more in edges)
    style.element_create('Check.mark', 'image', off, ('selected', 'focus', marked_focus), ('selected', marked), ('focus', off_focus), width=24, sticky='w')
    style.layout('Card.TCheckbutton', [('Checkbutton.padding', {'sticky': 'nsew', 'children': [('Check.mark', {'side': 'left', 'sticky': ''}),
                                                                                            ('Checkbutton.label', {'side': 'left', 'sticky': 'nsew'})]})])
    style.configure('Card.TCheckbutton', background=CARD, foreground=INK, padding=(0, 3))
    style.map('Card.TCheckbutton', background=[('active', CARD)], foreground=[('disabled', OFF)])
    # Saved jobs: plain rows on the card, the open one tinted
    style.layout('Jobs.Treeview', [('Treeview.treearea', {'sticky': 'nsew'})])
    style.configure('Jobs.Treeview', background=CARD, fieldbackground=CARD, foreground=SOFT, font=fonts['small'], borderwidth=0,
                    rowheight=tkfont.Font(root=root, font=fonts['small']).metrics('linespace') + 12)
    style.map('Jobs.Treeview', background=[('selected', ACCENT_BG)], foreground=[('selected', INK)])
    # Slim scrollbar without arrows
    tiles['thumb'] = shapes.tile(root, 8, 20, 4, BORDER_STRONG, BORDER_STRONG, CARD)
    tiles['thumb_over'] = shapes.tile(root, 8, 20, 4, '#565A68', '#565A68', CARD)
    style.element_create('Scroll.thumb', 'image', tiles['thumb'], ('pressed', tiles['thumb_over']), ('active', tiles['thumb_over']), border=(4, 6), padding=0, sticky='nsew')
    style.layout('Vertical.TScrollbar', [('Vertical.Scrollbar.trough', {'sticky': 'ns', 'children': [('Scroll.thumb', {'expand': '1', 'sticky': 'nsew'})]})])
    style.configure('Vertical.TScrollbar', background=CARD, troughcolor=CARD, bordercolor=CARD, lightcolor=CARD, darkcolor=CARD, borderwidth=0)
    # Tone pills: badge and highlighted step on a card, status strip on the canvas.
    for name, (ink, fill, edge) in TONES.items():
        style.element_create('Badge%s.tile' % name, 'image', box('badge_' + name, 10, fill, edge, CARD), border=11, padding=0, sticky='nsew')
        style.element_create('Strip%s.tile' % name, 'image', box('strip_' + name, 9, fill, edge, BG), border=10, padding=0, sticky='nsew')
        style.layout('%s.Badge.TLabel' % name, wrap('Badge%s.tile' % name, 'Label'))
        style.configure('%s.Badge.TLabel' % name, background=fill, foreground=ink, font=fonts['badge'], padding=(10, 3))
        style.layout('%s.Step.TFrame' % name, [('Badge%s.tile' % name, {'sticky': 'nsew'})])
        style.configure('%s.Step.TFrame' % name, background=fill)
        style.layout('%s.Strip.TLabel' % name, wrap('Strip%s.tile' % name, 'Label'))
        style.configure('%s.Strip.TLabel' % name, background=fill, foreground=ink, padding=(14, 9))
    # Step number discs and the product mark
    tiles['step_idle'] = shapes.tile(root, 24, 24, 12, RAISED, BORDER_STRONG, CARD)
    tiles['step_done'] = shapes.tile(root, 24, 24, 12, OK_BG, TONES['ok'][2], CARD, ink=OK, stroke=1.8,
                                     strokes=tuple(tuple((x * 1.5, y * 1.5) for x, y in segment) for segment in shapes.CHECK))
    for name, colour in (('accent', ACCENT), ('warn', WARN), ('err', ERR)):
        tiles['step_' + name] = shapes.tile(root, 24, 24, 12, colour, colour, TONES[name][1])
    tiles['mark'] = shapes.tile(root, 26, 26, 7, ACCENT, ACCENT, HEADER)


def apply(root):
    """Register the bundled fonts, then configure fonts and every ttk style. Returns the font table; its 'tiles'
    entry holds the drawn images. Repeating the call on the same root returns the first result."""
    cached = getattr(root, '_foundry_look', None)
    if cached is None:
        cached = _fonts(root)
        root.configure(background=BG)
        if sys.platform == 'darwin':
            try:  # dark title bar and native panels; older Tk has no such command
                root.tk.call('::tk::unsupported::MacWindowStyle', 'appearance', root, 'darkaqua')
            except tk.TclError:
                pass
        _styles(root, cached)
        root._foundry_look = cached
    return cached


def card(parent, title_key, labels, caps=None):
    """Rounded panel; returns (outer, body). The title label joins `labels` so it is localised.
    `caps` is a short index shown at the right of the header; `outer.head` takes other header items."""
    outer = ttk.Frame(parent, style='Panel.TFrame', padding=(20, 16, 20, 18))
    head = outer.head = ttk.Frame(outer, style='Card.TFrame')
    head.pack(fill='x')
    title = ttk.Label(head, style='Title.Card.TLabel')
    title.pack(side='left')
    labels[title_key] = title
    if caps:
        ttk.Label(head, text=caps, style='Index.Card.TLabel').pack(side='right')
    body = ttk.Frame(outer, style='Card.TFrame', padding=(0, 8, 0, 0))
    body.pack(fill='both', expand=True)
    return outer, body


def mark(outer, active):
    """Outline the panel that holds the controls of the current step."""
    outer.configure(style='Active.Panel.TFrame' if active else 'Panel.TFrame')


def review_tags(text, fonts):
    """Console colours for the review body; mark_review() assigns them line by line."""
    text.tag_configure('prose', font=fonts['base'], foreground=SOFT)
    text.tag_configure('file', foreground=MUTED)
    text.tag_configure('hunk', foreground=ACCENT_INK)
    text.tag_configure('add', foreground=OK, background=OK_BG)
    text.tag_configure('cut', foreground=ERR, background=ERR_BG)
    text.tag_raise('sel')


def _is_data(line):
    """JSON lines (brackets, quoted keys, bare literals) keep the mono font."""
    head = line.strip().rstrip(',')
    return not head or head[0] in '"{}[]' or head in ('true', 'false', 'null') or not head.strip('0123456789.eE+-')


def mark_review(text, diff_heading, diff_end):
    """Tag the review body: sentences in the UI font, the diff between the `diff_heading` and `diff_end` lines in +/- colours.
    The diff, JSON and hashes stay in mono. Only tags change; the text is untouched."""
    in_diff = False
    for number, line in enumerate(text.get('1.0', 'end-1c').split('\n'), 1):
        if line == diff_heading:
            in_diff, tag = True, 'prose'
        elif in_diff and line == diff_end:  # a diff line starts with a space, '+', '-', '@' or '\\', so the heading cannot be one
            in_diff, tag = False, 'prose'
        elif in_diff:
            tag = 'file' if line.startswith(('--- ', '+++ ')) else 'hunk' if line.startswith('@@') else 'add' if line.startswith('+') else 'cut' if line.startswith('-') else None
        else:
            tag = None if _is_data(line) or line.startswith('Plan hash:') else 'prose'
        if tag:
            text.tag_add(tag, '%d.0' % number, '%d.0 lineend+1c' % number)


class Stepper:
    """Three pipeline steps with connectors; paint() colours them from the current ledger state."""
    def __init__(self, parent, fonts):
        self.fonts, self.tiles = fonts, fonts['tiles']
        self.frame = ttk.Frame(parent, style='Panel.TFrame', padding=(12, 9))
        self.cells, self.badges, self.names, self.links = [], [], [], []
        for index in range(len(STEPS['en'])):
            if index:
                link = tk.Frame(self.frame, background=BORDER, height=2)
                link.grid(row=0, column=index * 2 - 1, sticky='ew', padx=6)
                self.frame.columnconfigure(index * 2 - 1, weight=1)
                self.links.append(link)
            cell = ttk.Frame(self.frame, style='Card.TFrame', padding=(8, 6, 14, 6))
            cell.grid(row=0, column=index * 2)
            badge = tk.Label(cell, compound='center', font=fonts['index'], borderwidth=0, highlightthickness=0, padx=0, pady=0)
            badge.pack(side='left')
            name = tk.Label(cell, borderwidth=0, padx=9)
            name.pack(side='left')
            self.cells.append(cell)
            self.badges.append(badge)
            self.names.append(name)

    def paint(self, state, language):
        done, flagged = PROGRESS.get(state, (0, None))
        alert = 'warn' if state == 'REJECTED' else 'err'
        for index, (cell, badge, name) in enumerate(zip(self.cells, self.badges, self.names)):
            if index == flagged:
                kind, disc, text, ink = alert, 'step_' + alert, '!', BG
            elif index < done:
                kind, disc, text, ink = None, 'step_done', '', OK
            elif index == done:
                kind, disc, text, ink = 'accent', 'step_accent', str(index + 1), ON_ACCENT
            else:
                kind, disc, text, ink = None, 'step_idle', str(index + 1), MUTED
            back = TONES[kind][1] if kind else CARD
            cell.configure(style='%s.Step.TFrame' % kind if kind else 'Card.TFrame')
            badge.configure(image=self.tiles[disc], text=text, foreground=ink, background=back)
            name.configure(text=STEPS.get(language, STEPS['en'])[index], background=back, font=self.fonts['title' if kind else 'base'],
                           foreground=INK if kind or index < done else MUTED)
        for index, link in enumerate(self.links):
            # Link k joins step k and k+1; it turns green once step k is completed.
            link.configure(background='#1F7A53' if index < done else BORDER)
