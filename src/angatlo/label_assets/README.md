# Label assets

These files are bundled with Angatlo so a label looks the same on every machine (ADR 0003). The label
drawer (`adapters/render.py`) serves them to Edge itself, and it refuses every other request.

## Fonts

They came from Google's fonts repository on 1 Dec 2026, at commit
`3be84ecb1cb6f259e6766badc72d86fcb28f5232`
(<https://github.com/google/fonts/tree/3be84ecb1cb6f259e6766badc72d86fcb28f5232/ofl>). They are licensed
under the SIL Open Font License 1.1, whose text is beside each font. The files are renamed and otherwise
unchanged.

| File | From | SHA-256 |
|---|---|---|
| `fonts/NotoSans.ttf` | `ofl/notosans/NotoSans[wdth,wght].ttf` | `bfb7bb691513f12e734dc346c03a03f784912432d7e3fa8e56efcf906fe86b3d` |
| `fonts/NotoSansDevanagari.ttf` | `ofl/notosansdevanagari/NotoSansDevanagari[wdth,wght].ttf` | `14ec4af41f27482216d1c2229f417ff9b1425e1babb014e57d1d40d03229853e` |
| `fonts/NotoSansTelugu.ttf` | `ofl/notosanstelugu/NotoSansTelugu[wdth,wght].ttf` | `e618af7bf999df192ed4f388eba2e563f2b5015034e9cbb317b5bd793bd7334d` |
| `fonts/NotoSansKannada.ttf` | `ofl/notosanskannada/NotoSansKannada[wdth,wght].ttf` | `cca4f3b3a8cb12fb261f1b43baf5d2f7f59d90fe123d41f0065ed3a183997ec9` |
| `fonts/OFL-NotoSans.txt` | `ofl/notosans/OFL.txt` | `cee9892f9f0cc8fe882c9e9537ee6a89621d86ee7ceaf70b02e2b2b1c25c061a` |
| `fonts/OFL-NotoSansDevanagari.txt` | `ofl/notosansdevanagari/OFL.txt` | `a216f6f8d85c7228093e0ee5e258d9d377e6671f68acb4db1930b29583d0f331` |
| `fonts/OFL-NotoSansTelugu.txt` | `ofl/notosanstelugu/OFL.txt` | `481c72a8f1b4f645a7e6b10326be41b2da2c15cb470ff48a07fab773eed00102` |
| `fonts/OFL-NotoSansKannada.txt` | `ofl/notosanskannada/OFL.txt` | `9d49a4e56df9b36403b139f48bf07fd87cc5e716cb3203c54b04b674adb16238` |

The chat page's fonts (`static/noto-sans-*.woff`, listed in `web_fonts.py`) are cut from these four by
`tools/make_web_fonts.py`: each keeps its script's characters only, at normal width, from regular to bold, and
keeps the font's copyright and licence in its name table.

Noto Sans capitals are 714 of its 1000 units high (its OS/2 table). `label_template.CAP_HEIGHT_EM` relies on
this figure to meet the minimum letter heights.

## The FSSAI logo (not here yet)

- The label must show the official FSSAI logo beside her number (FSS Labelling and Display Regulations
  2020, Reg 5(7)).
- Only the official file may go here, as `fssai-logo.png`. It must come from FSSAI itself; never a redrawn
  copy, and never a third-party download.
- Until it is added, every label is drawn as a draft: a dashed box stands where the logo goes, and the label
  says it is not ready to print. Once the logo is added, drafts are drawn again.
