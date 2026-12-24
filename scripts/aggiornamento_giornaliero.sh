#!/bin/bash
# Aggiornamento giornaliero del sito «Ordine Avvocati Potenza».
# Lo lancia ogni mattina macOS (launchd, vedi README). Si può lanciare anche a mano:
#     bash scripts/aggiornamento_giornaliero.sh
#
# Cosa fa:
#   1. scarica le modifiche già fatte da GitHub (notizie e udienze aggiornate in automatico ogni ora);
#   2. controlla il sito dell'Ordine (notizie e 64 pagine delle udienze);
#   3. importa i documenti nuovi della cartella ~/Desktop/AI/Sviluppo/Udienze non ancora pubblicati dall'Ordine;
#   4. se qualcosa è cambiato, lo pubblica sul sito (commit + push);
#   5. controlla che il sito risponda e manda una notifica se qualcosa non va.
# Il resoconto resta in ~/Library/Logs/OrdineAvvocatiPotenza.log

export PATH="/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
cd "$(dirname "$0")/.." || exit 1

LOG="$HOME/Library/Logs/OrdineAvvocatiPotenza.log"
SITO="https://avvocati-bacheca-potenza.github.io"
BLOCCO="/tmp/ordineavvocatipotenza-aggiornamento.lock"

notifica() {
  osascript -e "display notification \"$1\" with title \"Ordine Avvocati Potenza\" sound name \"Glass\"" >/dev/null 2>&1
}

# Una sola esecuzione per volta
if ! mkdir "$BLOCCO" 2>/dev/null; then
  if [ -n "$(find "$BLOCCO" -mmin +60 2>/dev/null)" ]; then rmdir "$BLOCCO"; mkdir "$BLOCCO" || exit 0; else exit 0; fi
fi
trap 'rmdir "$BLOCCO" 2>/dev/null' EXIT

{
  echo
  echo "=== $(date '+%F %T') — aggiornamento giornaliero ==="

  git pull -q --rebase --autostash || { echo "ERRORE: git pull fallito"; notifica "Aggiornamento giornaliero: impossibile scaricare da GitHub"; exit 1; }

  echo "-- Notizie dal sito dell'Ordine"
  python3 scripts/aggiorna_notizie.py 2>&1 | tail -5
  echo "-- Udienze dal sito dell'Ordine"
  python3 scripts/aggiorna_udienze.py 2>&1 | tail -5
  echo "-- Cartella Udienze"
  python3 scripts/importa_udienze_locali.py --notifica 2>&1 | grep -v "troppo vecchio"

  echo "-- Cartella Media (eventi formativi)"
  python3 scripts/importa_eventi_media.py --solo-avvisa --notifica 2>&1 | tail -5

  git add -A site/data site/udienze-locali site/img
  if git diff --cached --quiet; then
    echo "-- Nessuna modifica da pubblicare"
  else
    git diff --cached --stat | tail -8
    git commit -q -m "Aggiornamento giornaliero: notizie, udienze e documenti della cartella Udienze" \
      && git push -q && echo "-- Pubblicato su GitHub (il sito si aggiorna in circa un minuto)" \
      || { echo "ERRORE: pubblicazione non riuscita"; notifica "Aggiornamento giornaliero: pubblicazione non riuscita"; exit 1; }
  fi

  echo "-- Controllo del sito"
  for pagina in "" bacheca.html udienze.html data/udienze.json; do
    codice=$(curl -s -o /dev/null -w "%{http_code}" --max-time 30 "$SITO/$pagina")
    echo "   /$pagina -> $codice"
    if [ "$codice" != "200" ]; then notifica "Il sito non risponde correttamente (/$pagina: $codice)"; fi
  done
  echo "=== fine ==="
} >> "$LOG" 2>&1
