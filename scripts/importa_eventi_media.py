#!/usr/bin/env python3
"""Pubblica come eventi di «Formazione» le locandine nuove della cartella ~/Desktop/AI/Sviluppo/Media.

Per ogni immagine (o PDF) non ancora gestita: ne legge il testo con il riconoscimento testo di macOS
(scripts/ocr_locandina.swift), ricava titolo, data, ora, luogo e accreditamento e aggiunge l'evento a
site/data/annunci.json (in evidenza, con l'immagine; sparisce dopo la data dell'evento).
Non elenca i relatori. Se non trova una data futura certa, o se sembra una versione aggiornata di un
evento già pubblicato, NON pubblica e avvisa (con --notifica) perché lo controlli.

Uso:  python3 scripts/importa_eventi_media.py [--prova] [--notifica] [--cartella PERCORSO]
          [--tutti --oggi AAAA-MM-GG]   (solo per provare il riconoscimento sulle locandine già pubblicate)
          [--segna-esistenti]           (segna come già gestiti tutti i file attuali della cartella)
"""

import argparse
import datetime
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time

QUI = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, QUI)
from aggiorna_udienze import MESI, data_valida  # noqa: E402

SITE = os.path.join(QUI, "..", "site")
FILE_ANNUNCI = os.path.join(SITE, "data", "annunci.json")
REGISTRO = os.path.join(QUI, "media_gestiti.json")
CARTELLA_DEFAULT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "Media")
ESTENSIONI = (".jpg", ".jpeg", ".png", ".pdf", ".heic")
OCR_SORGENTE = os.path.join(QUI, "ocr_locandina.swift")
OCR_BINARIO = os.path.expanduser("~/Library/Caches/OrdineAvvocatiPotenza/ocr_locandina")
GIORNI = ["lunedì", "martedì", "mercoledì", "giovedì", "venerdì", "sabato", "domenica"]
MESE_NOME = {v: k for k, v in MESI.items() if len(k) > 4}
PAROLE_PICCOLE = {"di", "del", "della", "dei", "delle", "dell", "e", "ed", "in", "a", "al", "alla", "per", "con", "da", "il", "la", "le", "lo", "un", "una"}


def notifica(testo):
    try:
        subprocess.run(["osascript", "-e", 'display notification %s with title "Ordine Avvocati Potenza" sound name "Glass"' % json.dumps(testo)],
                       timeout=15, check=False)
    except OSError:
        pass


def bel_testo(s):
    """Testo tutto maiuscolo -> maiuscole solo dove servono."""
    s = s.strip()
    if not (s.isupper() and len(s) > 3):
        return s
    parole = s.lower().split(" ")
    return " ".join(p if (i > 0 and p in PAROLE_PICCOLE) else p[:1].upper() + p[1:] for i, p in enumerate(parole))


MANTIENI = {"coa": "COA", "croas": "CROAS", "cnf": "CNF", "ucpi": "UCPI", "adgi": "ADGI", "potenza": "Potenza", "basilicata": "Basilicata",
            "matera": "Matera", "venosa": "Venosa", "lagonegro": "Lagonegro", "roma": "Roma", "italia": "Italia", "riconosco": "Riconosco"}
CORREZIONI = [(r"protessional", "professional"), (r"\be accredit", "è accredit"), (r"\be stato accredit", "è stato accredit"),
              (r"\bL'evento e\b", "L'evento è"), (r"RICONOSCO", "Riconosco")]


def correggi(s):
    for rx, sost in CORREZIONI:
        s = re.sub(rx, sost, s)
    return s


def frase(s):
    s = correggi(s.strip())
    if s.isupper() and len(s) > 3:
        s = " ".join(MANTIENI.get(re.sub(r"\W", "", p.lower()), p.lower()) for p in s.split(" "))
    return s[:1].upper() + s[1:]


def prepara_ocr():
    if os.path.exists(OCR_BINARIO) and os.path.getmtime(OCR_BINARIO) >= os.path.getmtime(OCR_SORGENTE):
        return
    os.makedirs(os.path.dirname(OCR_BINARIO), exist_ok=True)
    subprocess.run(["swiftc", "-O", OCR_SORGENTE, "-o", OCR_BINARIO], check=True, capture_output=True, timeout=300)


def a_jpeg(percorso, dest, lato=1800):
    """Converte immagine o PDF (prima pagina) in JPEG, lato lungo massimo `lato`."""
    sorgente = percorso
    tmp = None
    if percorso.lower().endswith(".pdf"):
        tmp = tempfile.mkdtemp()
        subprocess.run(["qlmanage", "-t", "-s", str(lato), "-o", tmp, percorso], capture_output=True, timeout=120)
        trovati = [f for f in os.listdir(tmp) if f.endswith(".png")]
        if not trovati:
            raise RuntimeError("PDF non convertibile")
        sorgente = os.path.join(tmp, trovati[0])
    subprocess.run(["sips", "-Z", str(lato), "-s", "format", "jpeg", "-s", "formatOptions", "85", sorgente, "--out", dest],
                   check=True, capture_output=True, timeout=120)
    if tmp:
        shutil.rmtree(tmp, ignore_errors=True)


def leggi_righe(jpeg):
    prepara_ocr()
    out = subprocess.run([OCR_BINARIO, jpeg], capture_output=True, text=True, timeout=300)
    if out.returncode != 0:
        raise RuntimeError("riconoscimento testo non riuscito: " + out.stderr[:100])
    return [r for r in json.loads(out.stdout)["righe"] if r["c"] >= 0.4 and len(r["t"].strip()) >= 2]


RX_MESI = "|".join(sorted(MESI, key=len, reverse=True))
RX_DATA = re.compile(r"(\d{1,2})\s*°?\s*(%s)\b\.?\s*(\d{4})?" % RX_MESI, re.I)
RX_ORA = re.compile(r"\bore\s*(\d{1,2})(?:\s*[:.]\s*(\d{2}))?(?:\s*[-–]\s*(\d{1,2})\s*[:.]\s*(\d{2}))?", re.I)
RX_ORARIO = re.compile(r"\b(\d{1,2})\s*[:.]\s*(\d{2})\s*[-–]\s*(\d{1,2})\s*[:.]\s*(\d{2})")
RX_LUOGO = re.compile(r"\b(palazzo|aula|sala|via|viale|piazza|teatro|auditorium|biblioteca|biblomediateca|universit|hotel|centro|comune di|c/o|casa delle|castello|municipio|chiesa|convento|museo|villa)\b", re.I)
RX_PERSONA = re.compile(r"\b(dott|avv|prof|presidente|saluti|modera|introduce|interventi|intervengono|interverranno|relator|con il patrocinio|sostituto|procuratore|giudice|direttore|dirigente|giornalista|sindaco|assessore|consigliera?|magistrato)", re.I)
RX_ACCRED = re.compile(r"iscrizion|accredit|crediti|riconosco|formazione professionale|obbligatori", re.I)


def trova_date(testo, oggi):
    date = set()
    for g, mese, anno in RX_DATA.findall(testo):
        a = int(anno) if anno else oggi.year
        d = data_valida(int(g), MESI[mese.lower().rstrip(".")], a)
        if d and not anno and d < oggi - datetime.timedelta(days=120):
            d = data_valida(int(g), MESI[mese.lower().rstrip(".")], a + 1)
        if d:
            date.add(d)
    return sorted(date)


TIPI = {"convegno", "seminario", "incontro", "workshop", "webinar", "evento", "dibattito", "corso", "conferenza", "tavola rotonda", "formazione"}


def sovrapposizione(r, box):
    """Quanto la riga r è allineata orizzontalmente con il riquadro box (0-1)."""
    a1, a2 = r["x"], r["x"] + r["w"]
    b1, b2 = box[0], box[1]
    return max(0.0, min(a2, b2) - max(a1, b1)) / max(1e-6, min(r["w"], b2 - b1))


def titolo_evento(righe):
    """Il titolo è il testo più grande che non è data, ora o luogo e non sta nella fascia più alta (loghi, scritte nelle foto);
    sotto può esserci un sottotitolo allineato al titolo."""
    def esclusa(r):
        t = r["t"].lower()
        return bool(RX_DATA.search(t) or RX_ORA.search(t) or RX_ORARIO.search(t) or re.search(r"\b\d{1,2}\s*[:.]\s*\d{2}\b", t)
                    or t.strip().strip(".,") in set(GIORNI) or r["y"] < 0.08 or "@" in t)
    ordinate = sorted(righe, key=lambda r: r["y"])
    cand = [r for r in ordinate if not esclusa(r)]
    if not cand:
        return None, None
    hmax = max(r["h"] for r in cand)
    i0 = max(range(len(cand)), key=lambda i: cand[i]["h"])
    gruppo = [cand[i0]]
    box = [cand[i0]["x"], cand[i0]["x"] + cand[i0]["w"]]
    for passo in (-1, 1):  # righe contigue sopra e sotto con altezza simile
        i, corrente = i0 + passo, cand[i0]
        while 0 <= i < len(cand):
            r = cand[i]
            vicina = abs(r["y"] - corrente["y"]) < 2.4 * max(r["h"], corrente["h"]) + 0.015
            if r["h"] >= 0.6 * hmax and vicina and sovrapposizione(r, box) >= 0.3:
                gruppo.append(r)
                box = [min(box[0], r["x"]), max(box[1], r["x"] + r["w"])]
                corrente = r
                i += passo
            else:
                break
    gruppo.sort(key=lambda r: r["y"])
    gruppo = [r for r in gruppo if r["t"].strip().lower().strip(".,:") not in TIPI]
    if not gruppo:
        return None, None
    testi = [r["t"].strip() for r in gruppo]
    titolo = frase(" ".join(testi)) if all(t.isupper() for t in testi) else " ".join(testi)
    ultimo = gruppo[-1]
    sotto, prec = [], ultimo
    for r in [r for r in ordinate if r["y"] > ultimo["y"] + 1e-6][:6]:
        if r in cand and r["h"] >= 0.3 * hmax and r["y"] - prec["y"] < 2.0 * prec["h"] + 0.02 and sovrapposizione(r, box) >= 0.5 \
                and not RX_PERSONA.search(r["t"]) and not RX_LUOGO.search(r["t"]) and len(sotto) < 2:
            sotto.append(r)
            prec = r
        elif r["y"] - prec["y"] < 0.08 and sovrapposizione(r, box) < 0.5:
            continue  # testo in un'altra colonna (data, luogo...): si salta
        else:
            break
    sottotitolo = frase(" ".join(r["t"].strip() for r in sotto)) if sotto else None
    return titolo, sottotitolo


def descrivi(righe, oggi):
    testo = " ".join(r["t"] for r in righe)
    date = trova_date(testo, oggi)
    futuro = [d for d in date if d >= oggi]
    titolo, sottotitolo = titolo_evento(righe)
    fine_titolo = max([r["y"] for r in righe if titolo and r["t"].strip().lower() in titolo.lower()] or [0])
    luoghi, viste = [], set()
    for r in sorted(righe, key=lambda r: r["y"]):
        t = r["t"].strip()
        if r["y"] > fine_titolo and RX_LUOGO.search(t) and not RX_PERSONA.search(t) and not RX_DATA.search(t.lower()) \
                and not RX_ACCRED.search(t) and "@" not in t:
            chiave = re.sub(r"\W+", "", t.lower())
            if chiave not in viste and len(luoghi) < 2:
                viste.add(chiave)
                luoghi.append(bel_testo(t))
    accred = []
    ordinate = sorted(righe, key=lambda r: r["y"])
    for i, r in enumerate(ordinate):
        if RX_ACCRED.search(r["t"]) and r["y"] > 0.4:
            blocco, prec = [r], r
            box = [r["x"], r["x"] + r["w"]]
            for s in ordinate[i + 1:]:
                if s["y"] - prec["y"] < 0.035 and not RX_PERSONA.search(s["t"]) and sovrapposizione(s, box) >= 0.5 and "@" not in s["t"] \
                        and (RX_ACCRED.search(s["t"]) or s["t"][:1].islower() or "obbligatori" in s["t"].lower() or "partecipare" in s["t"].lower()):
                    blocco.append(s)
                    prec = s
                else:
                    break
            accred = [frase(b["t"]) if b["t"].isupper() else correggi(b["t"].strip()) for b in blocco]
            break
    for r in righe:
        m = re.match(r"^([A-ZÀ-Ù][\w'à-ù ]{2,25}),\s*\d{1,2}\s*(?:%s)\b" % RX_MESI, r["t"].strip(), re.I)
        if m and not RX_PERSONA.search(m.group(1)):
            luoghi.insert(0, bel_testo(m.group(1)))
            break
    m_ora = RX_ORA.search(testo)
    ora = None
    if m_ora:
        ora = "%d:%s" % (int(m_ora.group(1)), m_ora.group(2) or "00")
        if m_ora.group(3):
            ora += " – %d:%s" % (int(m_ora.group(3)), m_ora.group(4))
    else:
        m = RX_ORARIO.search(testo)
        if m:
            ora = "%d:%s – %d:%s" % (int(m.group(1)), m.group(2), int(m.group(3)), m.group(4))
    return {"titolo": titolo, "sottotitolo": sottotitolo, "date": date, "futuro": futuro, "ora": ora, "luoghi": luoghi,
            "accreditamento": " ".join(accred).replace("RICONOSCO", "Riconosco")}


def componi_testo(d):
    futuro = d["futuro"]
    def data_lunga(x):
        return "%s %d %s %d" % (GIORNI[x.weekday()], x.day, MESE_NOME[x.month], x.year)
    if len(futuro) == 1:
        riga1 = data_lunga(futuro[0]) + (", ore " + d["ora"] if d["ora"] else "")
    else:
        riga1 = "Incontri: " + ", ".join("%s %d %s" % (GIORNI[x.weekday()], x.day, MESE_NOME[x.month]) for x in futuro) + (" (ore %s)" % d["ora"] if d["ora"] else "")
    righe = [riga1[:1].upper() + riga1[1:]]
    if d["luoghi"]:
        righe.append(" – ".join(d["luoghi"]) if len(d["luoghi"]) > 1 and "\n" not in d["luoghi"][0] else d["luoghi"][0])
    testo = "\n".join(righe)
    if d["accreditamento"]:
        testo += "\n\n" + d["accreditamento"]
    return testo


def parole(s):
    return {p for p in re.findall(r"[a-zà-ù]{4,}", s.lower())}


def sembra_duplicato(titolo, scade, annunci):
    for a in annunci:
        if a.get("scade_il") == scade or (a.get("date_evento") and scade in a["date_evento"]):
            p1, p2 = parole(titolo), parole(a["titolo"])
            if p1 and p2 and len(p1 & p2) / min(len(p1), len(p2)) >= 0.5:
                return a
    return None


def slug(s):
    import unicodedata
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "-", s).strip("-")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--cartella", default=CARTELLA_DEFAULT)
    ap.add_argument("--prova", action="store_true")
    ap.add_argument("--notifica", action="store_true")
    ap.add_argument("--tutti", action="store_true")
    ap.add_argument("--solo-avvisa", action="store_true", help="non pubblica: segnala con una notifica le locandine nuove")
    ap.add_argument("--oggi")
    ap.add_argument("--segna-esistenti", action="store_true")
    args = ap.parse_args()
    oggi = datetime.date.fromisoformat(args.oggi) if args.oggi else datetime.date.today()

    registro = json.load(open(REGISTRO, encoding="utf-8")) if os.path.exists(REGISTRO) else {}
    dati = json.load(open(FILE_ANNUNCI, encoding="utf-8"))
    file_ok = [f for f in sorted(os.listdir(args.cartella)) if f.lower().endswith(ESTENSIONI) and not f.startswith(".")]

    if args.segna_esistenti:
        for f in file_ok:
            sha = hashlib.sha1(open(os.path.join(args.cartella, f), "rb").read()).hexdigest()
            registro.setdefault(sha, {"nome": f, "esito": "già gestito"})
        json.dump(registro, open(REGISTRO, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        print("segnati come già gestiti: %d file" % len(file_ok))
        return

    pubblicati, da_verificare = [], []
    for nome in file_ok:
        percorso = os.path.join(args.cartella, nome)
        sha = hashlib.sha1(open(percorso, "rb").read()).hexdigest()
        if sha in registro and not args.tutti:
            continue
        if args.solo_avvisa:
            print("LOCANDINA NUOVA: %s" % nome)
            da_verificare.append(nome)
            if not args.prova:
                registro[sha] = {"nome": nome, "esito": "segnalata"}
            continue
        tmp = tempfile.mkdtemp()
        try:
            jpeg = os.path.join(tmp, "locandina.jpg")
            a_jpeg(percorso, jpeg)
            d = descrivi(leggi_righe(jpeg), oggi)
        except Exception as e:  # noqa: BLE001
            print("DA VERIFICARE  %-50s lettura non riuscita: %s" % (nome[:50], e))
            da_verificare.append(nome)
            shutil.rmtree(tmp, ignore_errors=True)
            continue
        scade = d["futuro"][-1].isoformat() if d["futuro"] else None
        print("— %s" % nome)
        print("   titolo: %s%s" % (d["titolo"], (" — " + d["sottotitolo"]) if d["sottotitolo"] else ""))
        print("   date: %s | ora: %s | luogo: %s" % ([x.isoformat() for x in d["date"]], d["ora"], d["luoghi"]))
        if not d["titolo"] or not d["date"]:
            print("   -> DA VERIFICARE (titolo o data non riconosciuti)")
            da_verificare.append(nome)
            shutil.rmtree(tmp, ignore_errors=True)
            continue
        if not d["futuro"]:
            print("   -> evento già passato: non pubblicato")
            if not args.prova:
                registro[sha] = {"nome": nome, "esito": "evento passato"}
            shutil.rmtree(tmp, ignore_errors=True)
            continue
        titolo = d["titolo"] + ((" — " + d["sottotitolo"]) if d["sottotitolo"] else "")
        dup = None if args.tutti else sembra_duplicato(titolo, scade, dati["annunci"])
        if dup:
            print("   -> sembra una versione aggiornata dell'evento già pubblicato n. %s: DA VERIFICARE" % dup["id"])
            da_verificare.append(nome)
            shutil.rmtree(tmp, ignore_errors=True)
            continue
        testo = componi_testo(d)
        print("   testo:\n      " + testo.replace("\n", "\n      "))
        if not args.prova:
            nome_img = "%s-%s.jpg" % (slug(titolo)[:48].strip("-"), scade)
            shutil.copyfile(jpeg, os.path.join(SITE, "img", nome_img))
            nuovo = {"id": max(a["id"] for a in dati["annunci"]) + 1, "titolo": titolo, "testo": testo, "categoria": "Formazione",
                     "autore": None, "link": None, "immagine": "img/" + nome_img,
                     "immagine_alt": "Locandina dell'evento «%s»" % d["titolo"], "in_evidenza": True,
                     "pubblicato_il": oggi.isoformat(), "scade_il": scade}
            if len(d["futuro"]) > 1:
                nuovo["date_evento"] = [x.isoformat() for x in d["futuro"]]
            dati["annunci"].insert(0, nuovo)
            registro[sha] = {"nome": nome, "esito": "pubblicato", "id": nuovo["id"]}
            pubblicati.append(titolo)
            print("   -> PUBBLICATO come annuncio n. %d (fino al %s)" % (nuovo["id"], scade))
        shutil.rmtree(tmp, ignore_errors=True)

    if not args.prova and (pubblicati or registro):
        # eventi (con data) in ordine decrescente, poi gli annunci senza data
        eventi = sorted([a for a in dati["annunci"] if a.get("scade_il")], key=lambda a: a["scade_il"], reverse=True)
        altri = [a for a in dati["annunci"] if not a.get("scade_il")]
        dati["annunci"] = eventi + altri
        if pubblicati:
            json.dump(dati, open(FILE_ANNUNCI, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
            open(FILE_ANNUNCI, "a").write("\n")
        json.dump(registro, open(REGISTRO, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    if args.notifica and not args.prova:
        if pubblicati:
            notifica("Evento formativo pubblicato dalla cartella Media: %s" % pubblicati[0][:80])
        if da_verificare:
            notifica("Cartella Media: %d nuova/e locandina/e da pubblicare (%s)" % (len(da_verificare), da_verificare[0][:40]))
    if not (pubblicati or da_verificare or args.tutti):
        print("Nessuna locandina nuova.")


if __name__ == "__main__":
    main()
