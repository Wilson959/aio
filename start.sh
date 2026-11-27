#!/bin/bash
# start.sh — create all folders then run the bot
# Works on render.com, Railway, any Linux container

echo "Creating folder structure..."

# Staging vaults
mkdir -p vault/cookie/amzn
mkdir -p vault/cookie/nflx
mkdir -p vault/cookie/jhs

# Hit folders
mkdir -p hits/jhs
mkdir -p hits/_meta.json 2>/dev/null || true

# v7.8: Prime Cookies Hit and Netflix Cookies Hit
mkdir -p "Prime Cookies Hit"
mkdir -p "Netflix Cookies Hit"
mkdir -p "Netflix Cookies Hit/Premium"
mkdir -p "Netflix Cookies Hit/Standard"
mkdir -p "Netflix Cookies Hit/Standard_with_ads"
mkdir -p "Netflix Cookies Hit/Basic"
mkdir -p "Netflix Cookies Hit/Mobile"
mkdir -p "Netflix Cookies Hit/Free"
mkdir -p "Netflix Cookies Hit/Unknown"

# Temp folders
mkdir -p uploads
mkdir -p exports
mkdir -p cookie_exports
mkdir -p .state

# proxy.txt if missing
if [ ! -f proxy.txt ]; then
    echo "# Add proxies here, one per line" > proxy.txt
fi

echo "Folders created. Starting bot..."
echo "  vault/cookie/amzn: $(ls vault/cookie/amzn 2>/dev/null | wc -l) files"
echo "  vault/cookie/nflx: $(ls vault/cookie/nflx 2>/dev/null | wc -l) files"
echo "  vault/cookie/jhs:  $(ls vault/cookie/jhs 2>/dev/null | wc -l) files"
echo "  Prime Cookies Hit/: $(ls 'Prime Cookies Hit' 2>/dev/null | wc -l) files"
echo "  Netflix Cookies Hit/: $(ls 'Netflix Cookies Hit' 2>/dev/null | wc -l) files"

# Run the bot
exec python3 main.py
