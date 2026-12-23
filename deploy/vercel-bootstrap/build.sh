#!/bin/sh
# Vercel build used until the Vercel account is linked to GitHub: downloads the
# exact app commit from the public repo, tests and builds it (model weights
# included as static files). Vercel injects the VITE_SUPABASE_* env vars.
set -e
SHA=cd6466145e200d861845ac74bfd21331c9c08e19
curl -fsSL "https://codeload.github.com/Hossam-Rezk/smart-rehab-glove/tar.gz/$SHA" -o app.tgz
rm -rf app dist   # Vercel restores these from the previous build's cache
mkdir app
tar xzf app.tgz -C app --strip-components=1
cd app/web
npm ci
npm test
npm run build
echo "model sha256: $(sha256sum dist/model/rep_quality_model.json)"
mv dist ../../dist
