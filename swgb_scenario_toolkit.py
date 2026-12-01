#!/usr/bin/env python3
"""SWGB Scenario Toolkit — éditeur de scénario Star Wars Galactic Battlegrounds (.sc2/.scx).

Onglet « Joueurs » : nombre de joueurs, nom de faction, contrôle, IA, civilisation,
couleur, ressources de départ, population maximale, niveau tech de départ.
Onglet « Diplomatie » : attitude entre joueurs, victoire alliée.
Onglet « Victoire » : conditions de victoire globales.
Onglet « Unités désactivées » : unités que chaque joueur ne peut pas produire.

Les noms d'unités viennent de Data/genie_x2.dat (ou genie_x1.dat / GENIE.DAT),
les noms affichés et les civilisations des language*.dll.
"""
import json
import os
import re
import shutil
import struct
import sys
import zlib

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import GLib, Gtk  # noqa: E402

DEFAULT_SCENARIO_DIR = ("/media/stephane/DATA_2/SteamLibrary/steamapps/common/"
                        "STAR WARS - Galactic Battlegrounds Saga/Game/Scenario")
CACHE_DIR = os.path.expanduser("~/.cache/swgb-scenario-toolkit")
NB_PLAYERS = 8          # joueurs éditables dans le jeu
SEP = struct.pack("<i", -99)

RESOURCES = ("Nourriture", "Carbone", "Nova", "Minerai")
COLORS = ("Bleu", "Rouge", "Vert", "Jaune", "Cyan", "Violet", "Gris", "Orange")
AGES = {-1: "Par défaut", 0: "Tech Level 1", 1: "Tech Level 2", 2: "Tech Level 3",
        3: "Tech Level 4", 4: "Post-Tech Level 4"}
CONTROL = {1: "Humain", 0: "Ordinateur"}
# Diplomatie : grille de la section « victoire » / octets du joueur / valeurs pour l'IA
ALLY, NEUTRAL, ENEMY = 0, 1, 3
AI_STANCE = {ALLY: 2, NEUTRAL: 3, ENEMY: 4}
CIV_STRING_BASE = 10230                               # civ n → chaîne 10230 + n


# --------------------------------------------------------------------------
# Scénario
# --------------------------------------------------------------------------
class Scenario:
    """Lecture/écriture d'un scénario (en-tête non compressé + corps deflate).

    Repères dans le corps (format AoK/SWGB) :
      0x8      noms de faction, 16 × 256 octets
      0x1048   joueurs : 16 × (actif, humain, civ, ?) en int32
      sép. 1   ressources : 16 × (nova, carbone, nourriture, minerai, ?, ?) en int32
      sép. 2   10 int (victoire), diplomatie 16 × 16 int32, 11520 octets
      sép. 3   allied victory[16], désactivations (techs, unités, bâtiments),
               3 int, niveau tech de départ[16]
      sép. 4   caméra, type de carte, largeur, hauteur, tuiles,
               9, ressources « float » 8 × (nourriture, carbone, nova, minerai, ?, pop),
               unités posées (9 listes), puis 9 et données joueurs (nom, diplomatie, couleur…)
    """

    LAYOUTS = ((60, 60, 60), (30, 30, 20))            # emplacements (techs, unités, bâtiments)
    TAIL = 3 * 4 + 16 * 4                             # 3 int + niveaux tech
    NAMES, PLAYERS = 0x8, 0x1048

    def __init__(self, path):
        self.path = path
        data = open(path, "rb").read()
        header_len = struct.unpack_from("<I", data, 4)[0]
        self.header = bytearray(data[:8 + header_len])
        instr_len = struct.unpack_from("<I", self.header, 16)[0]
        self.header_count_off = 20 + instr_len + 4
        self.body = bytearray(zlib.decompress(data[8 + header_len:], -15))
        self._find_disables()
        try:
            self._find_player_sections()
            self.players_ok = True
        except (ValueError, struct.error) as e:
            self.players_ok = False
            self.players_error = str(e)

    # --- repérage ---------------------------------------------------------
    def _find_disables(self):
        b = self.body
        seps = [m.start() for m in re.finditer(re.escape(SEP), b)]
        for tech, unit, bldg in self.LAYOUTS:
            span = 64 + sum(64 + n * 16 * 4 for n in (tech, unit, bldg)) + self.TAIL
            for end in seps:
                start = end - span - 4
                if start >= 0 and b[start:start + 4] == SEP:
                    self.sep3, self.sep4, self.slots = start, end, unit
                    self.unit_count_off = start + 4 + 64 + 64 + tech * 16 * 4
                    return
        raise ValueError("Section des unités désactivées introuvable "
                         "(format de scénario non reconnu).")

    def _i32(self, off):
        return struct.unpack_from("<i", self.body, off)[0]

    def _find_player_sections(self):
        b = self.body
        self.ages_off = self.sep4 - 64
        self.allied_off = self.sep3 + 4
        sep2 = self.sep3 - 11520 - 1024 - 40 - 4
        sep1 = sep2 - 16 * 24 - 4
        if b[sep2:sep2 + 4] != SEP or b[sep1:sep1 + 4] != SEP:
            raise ValueError("sections ressources/diplomatie introuvables")
        self.sep1 = sep1
        self.res_int_off = sep1 + 4
        self.victory_off = sep2 + 4
        self.grid_off = sep2 + 4 + 40
        try:
            self._find_ai()
        except (ValueError, struct.error):
            self.ai = None                            # IA non éditables pour ce fichier
        # carte puis unités
        o = self.sep4 + 4
        w, h = struct.unpack_from("<ii", b, o + 12)
        o += 20 + w * h * 3
        if self._i32(o) != 9:
            raise ValueError("section des unités introuvable")
        self.res_float_off = o + 4
        o += 4 + 8 * 24
        for _ in range(9):
            o += 4 + 29 * self._i32(o)
        if self._i32(o) != 9:
            raise ValueError("données des joueurs introuvables")
        o += 4
        self.pd3 = []                       # (diplomatie octets, diplomatie IA, couleur, vict. alliée)
        for _ in range(8):
            o += 2 + struct.unpack_from("<H", b, o)[0] + 12
            allied = o
            o += 1
            dc = struct.unpack_from("<H", b, o)[0]
            if dc != 9:
                raise ValueError("données de diplomatie inattendues")
            dip = o + 2
            dip2 = dip + dc
            color = dip2 + 36
            self.pd3.append((dip, dip2, color, allied))
            o = color + 4
            vv = struct.unpack_from("<f", b, o)[0]
            count = struct.unpack_from("<H", b, o + 4)[0]
            o += 6 + (8 if vv == 2.0 else 0) + count * 44 + 7 + 4
        if o > len(b):
            raise ValueError("données des joueurs tronquées")

    def _s16(self, o):
        n = struct.unpack_from("<H", self.body, o)[0]
        return bytes(self.body[o + 2:o + 2 + n]), o + 2 + n

    def _find_ai(self):
        """IA : 16 noms, 16 scripts (.per) intégrés, 16 types, juste avant le séparateur 1."""
        o = self.PLAYERS + 16 * 16 + 9
        _, o = self._s16(o)                           # nom de fichier d'origine
        o += 6 * 4                                    # identifiants de chaînes des messages
        for _ in range(6 + 4):                        # messages + cinématiques
            _, o = self._s16(o)
        included, w, h = struct.unpack_from("<iii", self.body, o)
        o += 14
        if included:
            o += 40 + 256 * 4 + ((w * 8 + 31) // 32) * 4 * abs(h)   # image 8 bits
        for _ in range(32):                           # chaînes héritées, non utilisées
            _, o = self._s16(o)
        self.ai_off = o
        self.ai = []                                  # [nom, script, type] ×16
        for _ in range(16):
            name, o = self._s16(o)
            self.ai.append([name])
        for p in range(16):
            n = struct.unpack_from("<I", self.body, o + 8)[0]
            self.ai[p].append(bytes(self.body[o + 12:o + 12 + n]))
            o += 12 + n
        for p in range(16):
            self.ai[p].append(self.body[o + p])
        if o + 16 != self.sep1:
            raise ValueError("section des IA non reconnue")
        self.ai_dirty = False

    # --- IA, victoire, diplomatie ----------------------------------------
    def get_ai(self, p):
        """Nom de l'IA du joueur p (« RandomGame » = IA standard du jeu)."""
        return self.ai[p][0].decode("cp1252", "replace")

    def set_ai(self, p, name, script):
        """script=None : IA standard (RandomGame)."""
        new = ([b"RandomGame", b"", 1] if script is None
               else [name.encode("cp1252", "replace"), script, 0])
        if new != self.ai[p]:
            self.ai[p] = new
            self.ai_dirty = True

    VICTORY_FIELDS = ("conquest", "ruins", "artifacts", "discovery", "explored",
                      "gold", "all_custom", "mode", "score", "time")

    def get_victory(self):
        return dict(zip(self.VICTORY_FIELDS, struct.unpack_from("<10i", self.body, self.victory_off)))

    def set_victory(self, v):
        struct.pack_into("<10i", self.body, self.victory_off, *(v[k] for k in self.VICTORY_FIELDS))

    def get_allied_victory(self, p):
        return bool(self.body[self.pd3[p][3]])

    def set_allied_victory(self, p, value):
        self.body[self.pd3[p][3]] = int(value)
        struct.pack_into("<i", self.body, self.allied_off + 4 * p, int(value))

    # --- joueurs ----------------------------------------------------------
    def player_count(self):
        return struct.unpack_from("<I", self.header, self.header_count_off)[0]

    def get_player(self, p):
        b = self.body
        active, human, civ, _ = struct.unpack_from("<4i", b, self.PLAYERS + 16 * p)
        name = bytes(b[self.NAMES + 256 * p:self.NAMES + 256 * (p + 1)]).split(b"\0")[0]
        f = struct.unpack_from("<6f", b, self.res_float_off + 24 * p)
        return {
            "active": active, "human": human, "civ": civ,
            "name": name.decode("cp1252", "replace"),
            "res": [int(f[0]), int(f[1]), int(f[2]), int(f[3])],
            "pop": int(f[5]),
            "age": self._i32(self.ages_off + 4 * p),
            "color": self._i32(self.pd3[p][2]),
        }

    def set_player(self, p, d):
        b = self.body
        struct.pack_into("<3i", b, self.PLAYERS + 16 * p, d["active"], d["human"], d["civ"])
        raw = d["name"].encode("cp1252", "replace")[:255]
        b[self.NAMES + 256 * p:self.NAMES + 256 * (p + 1)] = raw.ljust(256, b"\0")
        food, carbon, nova, ore = d["res"]
        fo = self.res_float_off + 24 * p
        f = list(struct.unpack_from("<6f", b, fo))
        f[0:4] = food, carbon, nova, ore
        f[5] = d["pop"]
        struct.pack_into("<6f", b, fo, *f)
        struct.pack_into("<4i", b, self.res_int_off + 24 * p, nova, carbon, food, ore)
        struct.pack_into("<i", b, self.ages_off + 4 * p, d["age"])
        struct.pack_into("<i", b, self.pd3[p][2], d["color"])

    def set_player_count(self, n):
        struct.pack_into("<I", self.header, self.header_count_off, n)

    def get_stance(self, p, q):
        """Attitude du joueur p envers q (0-7) : ALLY, NEUTRAL ou ENEMY."""
        return self.body[self.pd3[p][0] + q + 1]

    def set_stance(self, p, q, stance):
        b = self.body
        struct.pack_into("<i", b, self.grid_off + 64 * p + 4 * q, stance)
        b[self.pd3[p][0] + q + 1] = stance
        struct.pack_into("<i", b, self.pd3[p][1] + 4 * (q + 1), AI_STANCE[stance])

    # --- unités désactivées ----------------------------------------------
    def get_units(self, player):
        n = self._i32(self.unit_count_off + 4 * player)
        if not 0 <= n <= self.slots:
            raise ValueError(f"Compteur invalide pour le joueur {player + 1}: {n}")
        lst = self.unit_count_off + 64 + player * self.slots * 4
        return list(struct.unpack_from(f"<{n}i", self.body, lst))

    def set_units(self, player, ids):
        if len(ids) > self.slots:
            raise ValueError(f"Joueur {player + 1}: {len(ids)} unités (max {self.slots}).")
        struct.pack_into("<i", self.body, self.unit_count_off + 4 * player, len(ids))
        lst = self.unit_count_off + 64 + player * self.slots * 4
        struct.pack_into(f"<{self.slots}i", self.body, lst, *(ids + [-1] * (self.slots - len(ids))))

    # --- enregistrement ---------------------------------------------------
    def save(self):
        backup = self.path + ".bak"
        if not os.path.exists(backup):
            shutil.copy2(self.path, backup)
        if self.ai is not None and self.ai_dirty:
            # section de taille variable : remplacée en dernier, puis tout est relu
            section = b"".join(struct.pack("<H", len(n)) + n for n, _, _ in self.ai)
            section += b"".join(struct.pack("<III", 0, 0, len(s)) + s for _, s, _ in self.ai)
            section += bytes(t for _, _, t in self.ai)
            self.body[self.ai_off:self.sep1] = section
        c = zlib.compressobj(9, zlib.DEFLATED, -15)
        out = bytes(self.header) + c.compress(bytes(self.body)) + c.flush()
        tmp = self.path + ".tmp"
        with open(tmp, "wb") as f:
            f.write(out)
        # Vérification avant de remplacer l'original
        if zlib.decompress(out[len(self.header):], -15) != bytes(self.body):
            os.remove(tmp)
            raise IOError("Vérification de la compression échouée, fichier non modifié.")
        os.replace(tmp, self.path)
        self.__init__(self.path)                      # positions à jour pour la suite
        return backup


# --------------------------------------------------------------------------
# Données du jeu (unités, civilisations)
# --------------------------------------------------------------------------
def find_dat(game_dir):
    for name in ("genie_x2.dat", "genie_x1.dat", "GENIE.DAT"):
        p = os.path.join(game_dir, "Data", name)
        if os.path.exists(p):
            return p
    raise FileNotFoundError("Aucun fichier genie*.dat trouvé dans " + game_dir + "/Data")


def parse_units(dat_path):
    """Retourne {id: (type, nom_interne, id_chaine_langue)}.

    Une fiche d'unité contient : type(u8), longueur_nom(u16), id(i16), id_langue(u16)...
    puis, 156 octets après le début, le nom, puis nom2 (u16 + chaîne), unit line,
    min tech level, id2, id3. On reconnaît les fiches par id == id2 == id3.
    """
    d = zlib.decompress(open(dat_path, "rb").read(), -15)
    units = {}
    for m in re.finditer(rb"\x00(?=[\x01-\x60]\x00)", d):
        e = m.start()
        n2 = d[e + 1]
        s2 = e + 3
        z = s2 + n2 - 1
        if z + 7 > len(d) or d[z] != 0 or not all(32 <= c < 127 for c in d[s2:z]):
            continue
        id2, id3 = struct.unpack_from("<hh", d, z + 4)
        if id2 != id3 or id2 < 0:
            continue
        for length in range(2, 62):
            ns = e - length + 1
            if ns < 160:
                break
            if (struct.unpack_from("<H", d, ns - 155)[0] == length
                    and struct.unpack_from("<h", d, ns - 153)[0] == id2
                    and all(32 <= c < 127 for c in d[ns:e])):
                if id2 not in units:
                    lang = struct.unpack_from("<H", d, ns - 151)[0]
                    units[id2] = (d[ns - 156], d[ns:e].decode(), lang)
                break
    return units


def parse_strings(game_dir):
    """Chaînes des language*.dll (les DLL d'extension remplacent les précédentes)."""
    try:
        import pefile
    except ImportError:
        return {}
    strings = {}
    for dll in ("language.dll", "language_x1.dll", "language_x2.dll"):
        p = os.path.join(game_dir, dll)
        if not os.path.exists(p):
            continue
        pe = pefile.PE(p, fast_load=True)
        pe.parse_data_directories(directories=[pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_RESOURCE"]])
        for typ in getattr(pe, "DIRECTORY_ENTRY_RESOURCE", None).entries:
            if typ.id != 6:                           # RT_STRING
                continue
            for blk in typ.directory.entries:
                base = (blk.id - 1) * 16
                for lang in blk.directory.entries:
                    raw = pe.get_data(lang.data.struct.OffsetToData, lang.data.struct.Size)
                    o = 0
                    for k in range(16):
                        if o + 2 > len(raw):
                            break
                        n = struct.unpack_from("<H", raw, o)[0]
                        o += 2
                        if n:
                            strings[base + k] = raw[o:o + 2 * n].decode("utf-16-le", "replace")
                        o += 2 * n
    return strings


def load_game_data(game_dir):
    """{"units": [(id, nom affiché, nom interne)] (type 70), "civs": {n: nom}}, en cache."""
    dat = find_dat(game_dir)
    key = f"v2-{os.path.basename(dat)}-{int(os.path.getmtime(dat))}-{os.path.getsize(dat)}"
    cache = os.path.join(CACHE_DIR, key + ".json")
    if os.path.exists(cache):
        data = json.load(open(cache))
        return {"units": [tuple(x) for x in data["units"]],
                "civs": {int(k): v for k, v in data["civs"].items()}}
    units = parse_units(dat)
    strings = parse_strings(game_dir)
    civs = {}
    for n in range(1, 64):
        name = strings.get(CIV_STRING_BASE + n)
        if not name:
            break
        civs[n] = name
    data = {"units": sorted((uid, strings.get(lang, "").strip() or name, name)
                            for uid, (typ, name, lang) in units.items() if typ == 70),
            "civs": civs}
    os.makedirs(CACHE_DIR, exist_ok=True)
    json.dump(data, open(cache, "w"))
    return data


# --------------------------------------------------------------------------
# Interface
# --------------------------------------------------------------------------
COL_ID, COL_NAME, COL_INTERNAL, COL_ALL = 0, 1, 2, 3
COL_P0 = 4                                            # colonnes joueurs 4..11


def combo(choices, value):
    """Liste déroulante {valeur: libellé} ; une valeur inconnue est conservée telle quelle."""
    c = Gtk.ComboBoxText()
    items = dict(choices)
    if value not in items:
        items[value] = f"Valeur {value}"
    for k, label in items.items():
        c.append(str(k), label)
    c.set_active_id(str(value))
    return c


def spin(value, maximum):
    s = Gtk.SpinButton.new_with_range(0, maximum, 100 if maximum > 1000 else 5)
    s.set_value(value)
    s.set_width_chars(6)
    return s


def bold(text):
    lbl = Gtk.Label(xalign=0)
    lbl.set_markup(f"<b>{GLib.markup_escape_text(text)}</b>")
    return lbl


def notify(widget, callback):
    """Appelle callback à chaque modification du widget."""
    if isinstance(widget, Gtk.SpinButton):
        widget.connect("value-changed", lambda *_: callback())
    elif isinstance(widget, (Gtk.Entry, Gtk.ComboBox)):
        widget.connect("changed", lambda *_: callback())
    elif isinstance(widget, Gtk.ToggleButton):
        widget.connect("toggled", lambda *_: callback())


def list_ai_scripts(game_dir):
    """{nom: chemin du .per} des IA du dossier Game/AI."""
    ai_dir = os.path.join(game_dir, "AI")
    if not os.path.isdir(ai_dir):
        return {}
    return {os.path.splitext(f)[0]: os.path.join(ai_dir, f)
            for f in sorted(os.listdir(ai_dir)) if f.lower().endswith(".per")}


AI_DEFAULT = "RandomGame"


class PlayersPage(Gtk.Box):
    """Onglet de configuration des joueurs."""

    def __init__(self, on_change, on_count):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=8, margin=8)
        self.on_change = on_change
        self.on_count = on_count
        self.rows = []
        top = Gtk.Box(spacing=6)
        top.pack_start(Gtk.Label(label="Nombre de joueurs :"), False, False, 0)
        self.count = Gtk.SpinButton.new_with_range(1, NB_PLAYERS, 1)
        self.count.connect("value-changed", self._count_changed)
        top.pack_start(self.count, False, False, 0)
        hint = Gtk.Label(xalign=0)
        hint.set_markup("<small>IA : script du dossier Game/AI, intégré au scénario à "
                        "l'enregistrement (utilisée seulement pour les joueurs « Ordinateur »).</small>")
        top.pack_start(hint, False, False, 12)
        self.pack_start(top, False, False, 0)
        self.grid = Gtk.Grid(column_spacing=6, row_spacing=4)
        sw = Gtk.ScrolledWindow()
        sw.add(self.grid)
        self.pack_start(sw, True, True, 0)
        self.message = Gtk.Label(xalign=0)
        self.pack_start(self.message, False, False, 0)

    def load(self, scen, civs, ai_scripts):
        for child in self.grid.get_children():
            self.grid.remove(child)
        self.rows = []
        self.ai_scripts = ai_scripts
        if not scen.players_ok:
            self.message.set_text("Configuration des joueurs indisponible pour ce fichier : "
                                  + scen.players_error)
            self.count.set_sensitive(False)
            return
        self.message.set_text("" if scen.ai is not None
                              else "Les IA de ce fichier ne sont pas modifiables (format non reconnu).")
        self.count.set_sensitive(True)
        heads = ["", "Nom de la faction", "Contrôle", "IA", "Civilisation", "Couleur",
                 *RESOURCES, "Population", "Niveau tech de départ"]
        for c, h in enumerate(heads):
            self.grid.attach(bold(h), c, 0, 1, 1)
        for p in range(NB_PLAYERS):
            d = scen.get_player(p)
            ai_choices = {AI_DEFAULT: "Standard (RandomGame)"}
            ai_choices.update({n: n for n in ai_scripts})
            current_ai = scen.get_ai(p) if scen.ai is not None else AI_DEFAULT
            if current_ai not in ai_choices:
                ai_choices[current_ai] = (f"{current_ai} (intégrée au scénario)" if current_ai
                                          else "(aucune)")
            ai = Gtk.ComboBoxText()
            for k, label in ai_choices.items():
                ai.append(k, label)
            ai.set_active_id(current_ai)
            w = {
                "label": Gtk.Label(label=f"Joueur {p + 1}", xalign=0),
                "name": Gtk.Entry(text=d["name"], placeholder_text=f"Joueur {p + 1}",
                                  width_chars=16, max_length=255),
                "human": combo(CONTROL, d["human"]),
                "ai": ai,
                "ai_initial": current_ai,
                "civ": combo(civs, d["civ"]),
                "color": combo(dict(enumerate(COLORS)), d["color"]),
                "res": [spin(v, 1_000_000) for v in d["res"]],
                "pop": spin(d["pop"], 10_000),
                "age": combo(AGES, d["age"]),
            }
            widgets = [w["label"], w["name"], w["human"], w["ai"], w["civ"], w["color"],
                       *w["res"], w["pop"], w["age"]]
            for c, widget in enumerate(widgets):
                self.grid.attach(widget, c, p + 1, 1, 1)
                notify(widget, self.on_change)
            ai.set_sensitive(scen.ai is not None)
            w["widgets"] = widgets
            self.rows.append(w)
        self.count.set_value(max(1, min(NB_PLAYERS, scen.player_count())))
        self._count_changed(None, notify=False)
        self.grid.show_all()

    def _count_changed(self, _spin, notify=True):
        n = self.count.get_value_as_int()
        for p, w in enumerate(self.rows):
            for widget in w["widgets"][1:]:
                widget.set_sensitive(p < n)
        self.on_count(n)
        if notify:
            self.on_change()

    def apply(self, scen):
        if not scen.players_ok:
            return
        n = self.count.get_value_as_int()
        scen.set_player_count(n)
        for p, w in enumerate(self.rows):
            scen.set_player(p, {
                "active": 1 if p < n else 0,
                "human": int(w["human"].get_active_id()),
                "civ": int(w["civ"].get_active_id()),
                "name": w["name"].get_text(),
                "res": [s.get_value_as_int() for s in w["res"]],
                "pop": w["pop"].get_value_as_int(),
                "age": int(w["age"].get_active_id()),
                "color": int(w["color"].get_active_id()),
            })
            ai = w["ai"].get_active_id()
            if scen.ai is None or ai == w["ai_initial"]:
                continue                              # IA inchangée (garde le script intégré)
            if ai == AI_DEFAULT:
                scen.set_ai(p, ai, None)
            else:
                scen.set_ai(p, ai, open(self.ai_scripts[ai], "rb").read())


class DiplomacyPage(Gtk.Box):
    """Onglet diplomatie : attitude de chaque joueur (ligne) envers chaque autre (colonne)."""

    STANCES = {ALLY: "Allié", NEUTRAL: "Neutre", ENEMY: "Ennemi"}
    TEAMS = {0: "Aucune", 1: "1", 2: "2", 3: "3", 4: "4"}

    def __init__(self, on_change):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=8, margin=8)
        self.on_change = on_change
        self.cells = {}
        self.allied = []
        self.teams = []
        info = Gtk.Label(xalign=0)
        info.set_markup("Chaque ligne indique comment le joueur considère les autres "
                        "(la diplomatie peut être asymétrique).\n<small>Victoire alliée : le joueur "
                        "gagne si ses alliés gagnent.</small>")
        self.pack_start(info, False, False, 0)
        self.grid = Gtk.Grid(column_spacing=6, row_spacing=4)
        self.pack_start(self.grid, False, False, 0)

        self.pack_start(Gtk.Separator(), False, False, 6)
        self.pack_start(bold("Remplissage rapide par équipes"), False, False, 0)
        tbox = Gtk.Box(spacing=6)
        for p in range(NB_PLAYERS):
            tbox.pack_start(Gtk.Label(label=f"J{p + 1}"), False, False, 0)
            t = combo(self.TEAMS, 0)
            self.teams.append(t)
            tbox.pack_start(t, False, False, 0)
        b = Gtk.Button(label="Appliquer les équipes")
        b.set_tooltip_text("Même équipe = alliés (et victoire alliée), sinon ennemis. "
                           "« Aucune » = ennemi de tous.")
        b.connect("clicked", self._apply_teams)
        tbox.pack_start(b, False, False, 12)
        self.pack_start(tbox, False, False, 0)

    def load(self, scen):
        for child in self.grid.get_children():
            self.grid.remove(child)
        self.cells, self.allied = {}, []
        self.set_sensitive(scen.players_ok)
        if not scen.players_ok:
            return
        for q in range(NB_PLAYERS):
            self.grid.attach(bold(f"envers J{q + 1}"), q + 1, 0, 1, 1)
        self.grid.attach(bold("Victoire alliée"), NB_PLAYERS + 1, 0, 1, 1)
        for p in range(NB_PLAYERS):
            self.grid.attach(bold(f"Joueur {p + 1}"), 0, p + 1, 1, 1)
            for q in range(NB_PLAYERS):
                if p == q:
                    self.grid.attach(Gtk.Label(label="—"), q + 1, p + 1, 1, 1)
                    continue
                c = combo(self.STANCES, scen.get_stance(p, q))
                notify(c, self.on_change)
                self.cells[p, q] = c
                self.grid.attach(c, q + 1, p + 1, 1, 1)
            a = Gtk.CheckButton(active=scen.get_allied_victory(p))
            notify(a, self.on_change)
            self.allied.append(a)
            self.grid.attach(a, NB_PLAYERS + 1, p + 1, 1, 1)
        self.grid.show_all()

    def set_count(self, n):
        for (p, q), c in self.cells.items():
            c.set_sensitive(p < n and q < n)
        for p, a in enumerate(self.allied):
            a.set_sensitive(p < n)

    def _apply_teams(self, _btn):
        teams = [int(t.get_active_id()) for t in self.teams]
        for (p, q), c in self.cells.items():
            same = teams[p] and teams[p] == teams[q]
            c.set_active_id(str(ALLY if same else ENEMY))
        for p, a in enumerate(self.allied):
            a.set_active(bool(teams[p]) and teams.count(teams[p]) > 1)

    def apply(self, scen):
        if not scen.players_ok:
            return
        for (p, q), c in self.cells.items():
            value = int(c.get_active_id())
            if value != scen.get_stance(p, q):
                scen.set_stance(p, q, value)
        for p, a in enumerate(self.allied):
            if a.get_active() != scen.get_allied_victory(p):
                scen.set_allied_victory(p, a.get_active())


class VictoryPage(Gtk.Box):
    """Onglet conditions de victoire globales."""

    MODES = {0: "Standard", 1: "Conquête", 2: "Limite de temps", 3: "Score",
             4: "Personnalisée"}

    def __init__(self, on_change):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=8, margin=12)
        self.on_change = on_change
        self.grid = Gtk.Grid(column_spacing=12, row_spacing=8)
        self.pack_start(self.grid, False, False, 0)
        note = Gtk.Label(xalign=0)
        note.set_markup("<small>Les conditions détaillées (conquête, holocrons, exploration, "
                        "conditions personnalisées) s'appliquent en mode « Personnalisée ».\n"
                        "Les conditions de victoire des déclencheurs ne sont pas modifiées ici.</small>")
        self.pack_start(note, False, False, 0)

    def load(self, scen):
        for child in self.grid.get_children():
            self.grid.remove(child)
        self.set_sensitive(scen.players_ok)
        if not scen.players_ok:
            return
        v = scen.get_victory()
        self.values = v
        self.mode = combo(self.MODES, v["mode"])
        self.score = spin(v["score"], 1_000_000)
        self.time = spin(v["time"] // 10, 100_000)
        self.conquest = Gtk.CheckButton(label="Conquête requise", active=bool(v["conquest"]))
        self.artifacts = spin(v["artifacts"], 100)
        self.explored = spin(v["explored"], 100)
        self.all_custom = Gtk.CheckButton(label="Toutes les conditions personnalisées sont requises "
                                                "(sinon une seule suffit)",
                                          active=bool(v["all_custom"]))
        rows = [("Type de victoire", self.mode),
                ("Score à atteindre (mode Score)", self.score),
                ("Limite de temps en années de jeu (mode Limite de temps)", self.time),
                ("", self.conquest),
                ("Holocrons à capturer", self.artifacts),
                ("Pourcentage de carte exploré", self.explored),
                ("", self.all_custom)]
        for r, (label, widget) in enumerate(rows):
            self.grid.attach(Gtk.Label(label=label, xalign=0), 0, r, 1, 1)
            self.grid.attach(widget, 1, r, 1, 1)
            notify(widget, self.on_change)
        self.mode.connect("changed", lambda *_: self._mode_changed())
        self._mode_changed()
        self.grid.show_all()

    def _mode_changed(self):
        mode = int(self.mode.get_active_id())
        self.score.set_sensitive(mode == 3)
        self.time.set_sensitive(mode == 2)
        for w in (self.conquest, self.artifacts, self.explored, self.all_custom):
            w.set_sensitive(mode == 4)

    def apply(self, scen):
        if not scen.players_ok:
            return
        v = dict(self.values)
        v.update(mode=int(self.mode.get_active_id()), score=self.score.get_value_as_int(),
                 conquest=int(self.conquest.get_active()), artifacts=self.artifacts.get_value_as_int(),
                 explored=self.explored.get_value_as_int(), all_custom=int(self.all_custom.get_active()))
        if self.time.get_value_as_int() != v["time"] // 10:   # garde la valeur exacte si inchangée
            v["time"] = self.time.get_value_as_int() * 10
        scen.set_victory(v)


class App(Gtk.Window):
    def __init__(self, path=None):
        super().__init__(title="SWGB Scenario Toolkit")
        self.set_default_size(1350, 720)
        self.scenario = None
        self.game = None
        self.dirty = False
        self.loading = False
        self.connect("delete-event", self.on_close)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, margin=8)
        self.add(box)

        bar = Gtk.Box(spacing=6)
        box.pack_start(bar, False, False, 0)
        b_open = Gtk.Button(label="Ouvrir un scénario…")
        b_open.connect("clicked", self.on_open)
        bar.pack_start(b_open, False, False, 0)
        self.b_save = Gtk.Button(label="Enregistrer")
        self.b_save.connect("clicked", self.on_save)
        self.b_save.set_sensitive(False)
        bar.pack_start(self.b_save, False, False, 0)
        self.lbl_file = Gtk.Label(label="Aucun scénario ouvert", xalign=0)
        self.lbl_file.set_ellipsize(3)
        bar.pack_start(self.lbl_file, True, True, 6)

        notebook = Gtk.Notebook()
        box.pack_start(notebook, True, True, 0)
        changed = lambda: self.set_dirty(True)  # noqa: E731
        self.diplomacy = DiplomacyPage(changed)
        self.victory = VictoryPage(changed)
        self.players = PlayersPage(changed, self.diplomacy.set_count)
        notebook.append_page(self.players, Gtk.Label(label="Joueurs"))
        notebook.append_page(self.diplomacy, Gtk.Label(label="Diplomatie"))
        notebook.append_page(self.victory, Gtk.Label(label="Victoire"))
        notebook.append_page(self._units_page(), Gtk.Label(label="Unités désactivées"))

        self.status = Gtk.Label(xalign=0)
        box.pack_start(self.status, False, False, 0)
        self.show_all()

        if path:
            GLib.idle_add(self.open_file, path)

    def _units_page(self):
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, margin=8)
        flt = Gtk.Box(spacing=6)
        page.pack_start(flt, False, False, 0)
        self.search = Gtk.SearchEntry(placeholder_text="Rechercher (nom, nom interne ou ID)…")
        self.search.connect("search-changed", lambda *_: self.filter.refilter())
        flt.pack_start(self.search, True, True, 0)
        self.only_disabled = Gtk.CheckButton(label="Seulement les unités désactivées")
        self.only_disabled.connect("toggled", lambda *_: self.filter.refilter())
        flt.pack_start(self.only_disabled, False, False, 0)

        self.store = Gtk.ListStore(int, str, str, bool, *([bool] * NB_PLAYERS))
        self.filter = self.store.filter_new()
        self.filter.set_visible_func(self.visible)
        self.sorted_model = Gtk.TreeModelSort(model=self.filter)
        self.view = Gtk.TreeView(model=self.sorted_model)
        for title, col in (("ID", COL_ID), ("Nom en jeu", COL_NAME), ("Nom interne", COL_INTERNAL)):
            c = Gtk.TreeViewColumn(title, Gtk.CellRendererText(), text=col)
            c.set_sort_column_id(col)
            c.set_resizable(True)
            self.view.append_column(c)
        for i, title in enumerate(["Tous"] + [f"J{p + 1}" for p in range(NB_PLAYERS)]):
            r = Gtk.CellRendererToggle()
            r.connect("toggled", self.on_toggle, COL_ALL + i)
            self.view.append_column(Gtk.TreeViewColumn(title, r, active=COL_ALL + i))
        sw = Gtk.ScrolledWindow()
        sw.add(self.view)
        page.pack_start(sw, True, True, 0)
        return page

    # --- filtre -----------------------------------------------------------
    def visible(self, model, it, _data):
        if self.only_disabled.get_active() and not any(
                model[it][COL_P0 + p] for p in range(NB_PLAYERS)):
            return False
        q = self.search.get_text().strip().lower()
        if not q:
            return True
        row = model[it]
        return q in row[COL_NAME].lower() or q in row[COL_INTERNAL].lower() or q == str(row[COL_ID])

    # --- fichiers ---------------------------------------------------------
    def on_open(self, _btn):
        if not self.confirm_discard():
            return
        dlg = Gtk.FileChooserDialog(title="Ouvrir un scénario", parent=self,
                                    action=Gtk.FileChooserAction.OPEN)
        dlg.add_buttons("Annuler", Gtk.ResponseType.CANCEL, "Ouvrir", Gtk.ResponseType.OK)
        f = Gtk.FileFilter()
        f.set_name("Scénarios SWGB (*.sc2, *.scx)")
        f.add_pattern("*.sc2")
        f.add_pattern("*.scx")
        dlg.add_filter(f)
        if os.path.isdir(DEFAULT_SCENARIO_DIR):
            dlg.set_current_folder(DEFAULT_SCENARIO_DIR)
        if dlg.run() == Gtk.ResponseType.OK:
            path = dlg.get_filename()
            dlg.destroy()
            self.open_file(path)
        else:
            dlg.destroy()

    def open_file(self, path):
        try:
            scen = Scenario(path)
            game_dir = os.path.dirname(os.path.dirname(os.path.abspath(path)))
            if not os.path.isdir(os.path.join(game_dir, "Data")):   # scénario hors du jeu
                game_dir = os.path.dirname(DEFAULT_SCENARIO_DIR)
            if not self.game:
                self.status.set_text("Lecture des données du jeu (première fois : quelques secondes)…")
                while Gtk.events_pending():
                    Gtk.main_iteration()
                self.game = load_game_data(game_dir)
        except Exception as e:  # noqa: BLE001 – affiché à l'utilisateur
            self.error(f"Impossible d'ouvrir {os.path.basename(path)} :\n{e}")
            return
        self.scenario = scen
        self.loading = True
        self.diplomacy.load(scen)
        self.victory.load(scen)
        self.players.load(scen, self.game["civs"], list_ai_scripts(game_dir))
        disabled = [set(scen.get_units(p)) for p in range(NB_PLAYERS)]
        known = {u[0] for u in self.game["units"]}
        self.store.clear()
        extra = sorted(set().union(*disabled) - known)
        for uid, name, internal in self.game["units"] + [(i, "(inconnue)", "") for i in extra]:
            flags = [uid in disabled[p] for p in range(NB_PLAYERS)]
            self.store.append([uid, name, internal, all(flags)] + flags)
        self.loading = False
        self.lbl_file.set_text(path)
        self.b_save.set_sensitive(True)
        self.set_dirty(False)

    def on_save(self, _btn):
        try:
            self.players.apply(self.scenario)
            self.diplomacy.apply(self.scenario)
            self.victory.apply(self.scenario)
            for p in range(NB_PLAYERS):
                old = self.scenario.get_units(p)
                checked = {row[COL_ID] for row in self.store if row[COL_P0 + p]}
                # garde l'ordre existant, ajoute les nouvelles à la fin
                ids = [i for i in old if i in checked] + sorted(checked - set(old))
                self.scenario.set_units(p, ids)
            backup = self.scenario.save()
        except Exception as e:  # noqa: BLE001
            self.error(f"Échec de l'enregistrement :\n{e}")
            return
        self.set_dirty(False)
        self.status.set_text(self.status.get_text() + f"   ✔ Enregistré (sauvegarde : {os.path.basename(backup)})")

    # --- édition ----------------------------------------------------------
    def on_toggle(self, _renderer, path, col):
        it = self.filter.convert_iter_to_child_iter(
            self.sorted_model.convert_iter_to_child_iter(self.sorted_model.get_iter(path)))
        row = self.store[it]
        value = not row[col]
        cols = range(COL_P0, COL_P0 + NB_PLAYERS) if col == COL_ALL else [col]
        for c in cols:
            if value and not row[c] and self.count(c - COL_P0) >= self.scenario.slots:
                self.error(f"Le joueur {c - COL_P0 + 1} a déjà {self.scenario.slots} "
                           "unités désactivées (maximum).")
                return
        for c in cols:
            row[c] = value
        row[COL_ALL] = all(row[COL_P0 + p] for p in range(NB_PLAYERS))
        self.set_dirty(True)

    def count(self, player):
        return sum(1 for row in self.store if row[COL_P0 + player])

    def set_dirty(self, dirty):
        if self.loading:
            return
        self.dirty = dirty
        counts = "  ".join(f"J{p + 1}: {self.count(p)}" for p in range(NB_PLAYERS))
        self.status.set_text(f"Unités désactivées — {counts}"
                             + ("   • modifications non enregistrées" if dirty else ""))

    # --- dialogues --------------------------------------------------------
    def error(self, msg):
        d = Gtk.MessageDialog(parent=self, message_type=Gtk.MessageType.ERROR,
                              buttons=Gtk.ButtonsType.OK, text=msg)
        d.run()
        d.destroy()

    def confirm_discard(self):
        if not self.dirty:
            return True
        d = Gtk.MessageDialog(parent=self, message_type=Gtk.MessageType.QUESTION,
                              buttons=Gtk.ButtonsType.YES_NO,
                              text="Des modifications ne sont pas enregistrées. Les abandonner ?")
        ok = d.run() == Gtk.ResponseType.YES
        d.destroy()
        return ok

    def on_close(self, *_):
        if not self.confirm_discard():
            return True
        Gtk.main_quit()
        return False


if __name__ == "__main__":
    App(sys.argv[1] if len(sys.argv) > 1 else None)
    Gtk.main()
