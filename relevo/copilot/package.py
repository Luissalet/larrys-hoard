"""Construye el VSIX local con los tres ficheros de la extensión, sin npm."""
import json
from pathlib import Path
from xml.etree import ElementTree as ET
from zipfile import ZipFile, ZIP_DEFLATED

ROOT=Path(__file__).resolve().parent
VSIX="http://schemas.microsoft.com/developer/vsx-schema/2011"

def build():
    manifest=json.loads((ROOT/"extension"/"package.json").read_text(encoding="utf-8"))
    def child(parent,tag,**attrs):
        return ET.SubElement(parent,tag,attrs)
    root=ET.Element("PackageManifest",{"Version":"2.0.0","xmlns":VSIX})
    meta=child(root,"Metadata")
    child(meta,"Identity",Language="es-ES",Id=manifest["name"],Version=manifest["version"],Publisher=manifest["publisher"])
    child(meta,"DisplayName").text=manifest["displayName"]
    child(meta,"Description").text=manifest["description"]
    child(meta,"Categories").text="Machine Learning,Other"
    props=child(meta,"Properties")
    child(props,"Property",Id="Microsoft.VisualStudio.Code.Engine",Value=manifest["engines"]["vscode"])
    child(props,"Property",Id="Microsoft.VisualStudio.Code.ExtensionKind",Value="workspace")
    child(child(root,"Installation"),"InstallationTarget",Id="Microsoft.VisualStudio.Code")
    child(root,"Dependencies")
    child(child(root,"Assets"),"Asset",Type="Microsoft.VisualStudio.Code.Manifest",Path="extension/package.json",Addressable="true")
    types=ET.Element("Types",{"xmlns":"http://schemas.openxmlformats.org/package/2006/content-types"})
    for ext,mime in (("json","application/json"),("js","application/javascript"),("vsixmanifest","text/xml")):
        child(types,"Default",Extension=ext,ContentType=mime)
    dest=ROOT/"relevo-copilot.vsix"
    with ZipFile(dest,"w",ZIP_DEFLATED) as z:
        z.writestr("extension.vsixmanifest",ET.tostring(root,encoding="utf-8",xml_declaration=True))
        z.writestr("[Content_Types].xml",ET.tostring(types,encoding="utf-8",xml_declaration=True))
        for name in ("package.json","extension.js","bridge.js"):
            z.write(ROOT/"extension"/name,"extension/"+name)
    return dest

if __name__=="__main__":
    print(build())

