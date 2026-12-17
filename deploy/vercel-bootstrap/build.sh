#!/bin/sh
# Vercel build used until the Vercel account is linked to GitHub: downloads the
# exact app commit from the public repo, tests and builds it (model weights
# included as static files). Vercel injects the VITE_SUPABASE_* env vars.
set -e
SHA=4b2136f01eb42b41de08ea19d928f2fa974d12db
curl -fsSL "https://codeload.github.com/Hossam-Rezk/smart-rehab-glove/tar.gz/$SHA" -o app.tgz
mkdir app && tar xzf app.tgz -C app --strip-components=1
cd app/web
npm ci
npm test
npm run build
echo "model sha256: $(sha256sum dist/model/rep_quality_model.json)"
rm -rf ../../dist && mv dist ../../dist
