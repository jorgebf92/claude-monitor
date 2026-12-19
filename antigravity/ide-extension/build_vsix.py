#!/usr/bin/env python3
"""Empaqueta la extensión visual de Antigravity IDE (VS Code) en un archivo .vsix autocontenido
sin requerir dependencias externas de npm (`vsce`)."""
from __future__ import annotations

import json
import os
import zipfile

EXT_DIR = os.path.dirname(os.path.abspath(__file__))
AGY_DIR = os.path.dirname(EXT_DIR)
REPO_ROOT = os.path.dirname(AGY_DIR)
OUT_VSIX = os.path.join(AGY_DIR, "claude-monitor-antigravity-0.9.0.vsix")

CONTENT_TYPES_XML = """<?xml version="1.0" encoding="utf-8"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
  <Default Extension="json" ContentType="application/json"/>
  <Default Extension="js" ContentType="application/javascript"/>
  <Default Extension="html" ContentType="text/html"/>
  <Default Extension="py" ContentType="text/x-python"/>
  <Default Extension="pyw" ContentType="text/x-python"/>
  <Default Extension="svg" ContentType="image/svg+xml"/>
  <Default Extension="png" ContentType="image/png"/>
  <Default Extension="md" ContentType="text/markdown"/>
  <Default Extension="vsixmanifest" ContentType="text/xml"/>
  <Default Extension="txt" ContentType="text/plain"/>
</Types>
"""


def ensure_logo_png(dest: str) -> None:
    if os.path.isfile(dest):
        return
    from PIL import Image, ImageDraw
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    im = Image.new("RGBA", (256, 256), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    d.rounded_rectangle((20, 20, 236, 236), radius=46, fill=(18, 24, 34, 255), outline=(96, 165, 250, 180), width=6)
    d.rounded_rectangle((62, 108, 94, 186), radius=10, fill=(74, 222, 128, 255))
    d.rounded_rectangle((112, 68, 144, 186), radius=10, fill=(96, 165, 250, 255))
    d.rounded_rectangle((162, 128, 194, 186), radius=10, fill=(250, 204, 21, 255))
    d.line((52, 202, 204, 202), fill=(154, 163, 173, 255), width=8)
    d.ellipse((181, 53, 203, 75), fill=(74, 222, 128, 255))
    im.resize((128, 128), Image.LANCZOS).save(dest)


def make_manifest(pkg: dict) -> str:
    return f"""<?xml version="1.0" encoding="utf-8"?>
<PackageManifest Version="2.0.0" xmlns="http://schemas.microsoft.com/developer/vsx-schema/2011" xmlns:d="http://schemas.microsoft.com/developer/vsx-schema-design/2011">
  <Metadata>
    <Identity Language="es" Id="{pkg['name']}" Version="{pkg['version']}" Publisher="{pkg['publisher']}" />
    <DisplayName>{pkg['displayName']}</DisplayName>
    <Description xml:space="preserve">{pkg['description']}</Description>
    <Tags>antigravity,claude,codex,gemini,monitor,quota</Tags>
    <Categories>Other,Visualization</Categories>
    <GalleryFlags>Public</GalleryFlags>
    <Properties>
      <Property Id="Microsoft.VisualStudio.Code.Engine" Value="{pkg['engines']['vscode']}" />
      <Property Id="Microsoft.VisualStudio.Code.ExtensionDependencies" Value="" />
      <Property Id="Microsoft.VisualStudio.Code.ExtensionPack" Value="" />
      <Property Id="Microsoft.VisualStudio.Code.ExtensionKind" Value="ui,workspace" />
    </Properties>
    <Icon>extension/assets/logo.png</Icon>
  </Metadata>
  <Installation>
    <InstallationTarget Id="Microsoft.VisualStudio.Code"/>
  </Installation>
  <Dependencies/>
  <Assets>
    <Asset Type="Microsoft.VisualStudio.Code.Manifest" Path="extension/package.json" Addressable="true" />
    <Asset Type="Microsoft.VisualStudio.Services.Content.Details" Path="extension/README.md" Addressable="true" />
    <Asset Type="Microsoft.VisualStudio.Services.Icons.Default" Path="extension/assets/logo.png" Addressable="true" />
  </Assets>
</PackageManifest>
"""


def build(out_path: str = OUT_VSIX) -> str:
    pkg = json.load(open(os.path.join(EXT_DIR, "package.json"), encoding="utf-8"))
    logo_png = os.path.join(EXT_DIR, "assets", "logo.png")
    ensure_logo_png(logo_png)

    with zipfile.ZipFile(out_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", CONTENT_TYPES_XML.strip())
        zf.writestr("extension.vsixmanifest", make_manifest(pkg).strip())

        for rel in ("package.json", "extension.js", "assets/sidebar-icon.svg", "assets/logo.png"):
            zf.write(os.path.join(EXT_DIR, rel), f"extension/{rel}")

        readme_src = os.path.join(REPO_ROOT, "ANTIGRAVITY.md")
        if not os.path.isfile(readme_src):
            readme_src = os.path.join(REPO_ROOT, "README.md")
        zf.write(readme_src, "extension/README.md")
        zf.write(os.path.join(REPO_ROOT, "LICENSE"), "extension/LICENSE")
        zf.write(os.path.join(REPO_ROOT, "NOTICE"), "extension/NOTICE")

        for rel_file in ("antigravity/mcp_server.py", "antigravity/ui_app.html"):
            zf.write(os.path.join(REPO_ROOT, rel_file), f"extension/backend/{rel_file}")

        coll_dir = os.path.join(REPO_ROOT, "collector")
        for dirpath, dirnames, filenames in os.walk(coll_dir):
            dirnames[:] = [d for d in dirnames if d != "__pycache__"]
            for fn in filenames:
                if fn.endswith(".pyc"):
                    continue
                full = os.path.join(dirpath, fn)
                arc = "extension/backend/" + os.path.relpath(full, REPO_ROOT).replace("\\", "/")
                zf.write(full, arc)

    return out_path


if __name__ == "__main__":
    out = build()
    print(f"VSIX generado: {out} ({os.path.getsize(out)} bytes)")
