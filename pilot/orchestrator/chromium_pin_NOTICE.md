# Chromium headless shell: copy kept by this repository (CHG-0912)

The release assets tagged `lf-chromium-headless-shell-<revision>` of this repository are
**unmodified copies** of the archive that Playwright publishes for the Chromium headless shell
it pins (`chromium_pin.json`: Playwright version, revision, Chromium version, original URL,
sha256 of the archive and of every extracted file). They exist only so that the automatic
examiner, whose network cannot reach Playwright's CDN, runs exactly the build that the Worker
downloads from that CDN. Nothing is rebuilt, patched or repackaged.

- Upstream archive: Playwright's Chromium build, `builds/chromium/<revision>/chromium-headless-shell-linux.zip`
  on `cdn.playwright.dev` (Microsoft Playwright, Apache-2.0 tooling).
- Software: Chromium, (c) The Chromium Authors, BSD-3-Clause (text below), together with the
  open-source licenses of the third-party components it bundles. The complete source code and
  every third-party license file of this version are public at
  `https://chromium.googlesource.com/chromium/src/+/refs/tags/<browser_version>` (today 141.0.7390.37; see `LICENSE` and the
  `third_party/**/LICENSE*` files; `tools/licenses/licenses.py` produces the credits).
- No trademark is used: the binary is Chromium's open-source headless shell, not Google Chrome.

## Chromium LICENSE (tag 141.0.7390.37)

```
// Copyright 2015 The Chromium Authors
//
// Redistribution and use in source and binary forms, with or without
// modification, are permitted provided that the following conditions are
// met:
//
//    * Redistributions of source code must retain the above copyright
// notice, this list of conditions and the following disclaimer.
//    * Redistributions in binary form must reproduce the above
// copyright notice, this list of conditions and the following disclaimer
// in the documentation and/or other materials provided with the
// distribution.
//    * Neither the name of Google LLC nor the names of its
// contributors may be used to endorse or promote products derived from
// this software without specific prior written permission.
//
// THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS
// "AS IS" AND ANY EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT
// LIMITED TO, THE IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS FOR
// A PARTICULAR PURPOSE ARE DISCLAIMED. IN NO EVENT SHALL THE COPYRIGHT
// OWNER OR CONTRIBUTORS BE LIABLE FOR ANY DIRECT, INDIRECT, INCIDENTAL,
// SPECIAL, EXEMPLARY, OR CONSEQUENTIAL DAMAGES (INCLUDING, BUT NOT
// LIMITED TO, PROCUREMENT OF SUBSTITUTE GOODS OR SERVICES; LOSS OF USE,
// DATA, OR PROFITS; OR BUSINESS INTERRUPTION) HOWEVER CAUSED AND ON ANY
// THEORY OF LIABILITY, WHETHER IN CONTRACT, STRICT LIABILITY, OR TORT
// (INCLUDING NEGLIGENCE OR OTHERWISE) ARISING IN ANY WAY OUT OF THE USE
// OF THIS SOFTWARE, EVEN IF ADVISED OF THE POSSIBILITY OF SUCH DAMAGE.
```
