#!/usr/bin/env python3
"""Generate the 'Save to Jango Brain' Apple Shortcut (Share Sheet extension) for this Mac mini.

Contains the CAPTURE-scope token (can only add items to the inbox), so the file is written 0600 under config/shortcuts and signed with
`shortcuts sign`. AirDrop it to your iPhone/iPad, or follow docs/MOBILE_CAPTURE.md to build it by hand (no token ever needs to be in a file).
Usage: make_shortcut.py <base-url e.g. https://your-mac.your-tailnet.ts.net:10000> [out-dir]
"""
import os
import plistlib
import subprocess
import sys
import uuid
from pathlib import Path

base = sys.argv[1].rstrip("/")
out_dir = Path(sys.argv[2]) if len(sys.argv) > 2 else Path.home() / "JangoAI" / "config" / "shortcuts"
tok = subprocess.run(["/usr/bin/security", "find-generic-password", "-s", "com.jango.brain", "-a", "api_token_capture", "-w"], capture_output=True, text=True).stdout.strip()
if not tok:
    sys.exit("no capture token in the Keychain; run: jangobrain token ensure")

ask_id, post_id, note_id = (str(uuid.uuid4()).upper() for _ in range(3))
OBJ = "￼"


def text(s, attach=None):
    v = {"string": s}
    if attach:
        v["attachmentsByRange"] = attach
    return {"Value": v, "WFSerializationType": "WFTextTokenString"}


def field(key, value, kind=0):
    return {"WFItemType": kind, "WFKey": text(key), "WFValue": value}


provided = {"{0, 1}": {"OutputName": "Provided Input", "OutputUUID": ask_id, "Type": "ActionOutput"}}
# a variable-valued (file) form field is a token-attachment parameter state wrapping the attachment itself
shared_text = text(OBJ, {"{0, 1}": {"Type": "ExtensionInput"}})
shared_input = {"Value": {"Value": {"Type": "ExtensionInput"}, "WFSerializationType": "WFTextTokenAttachment"}, "WFSerializationType": "WFTokenAttachmentParameterState"}

actions = [
    {"WFWorkflowActionIdentifier": "is.workflow.actions.ask", "WFWorkflowActionParameters": {
        "UUID": ask_id, "WFAskActionPrompt": "Why am I saving this? (optional - leave blank to skip)", "WFInputType": "Text"}},
    {"WFWorkflowActionIdentifier": "is.workflow.actions.downloadurl", "WFWorkflowActionParameters": {
        "UUID": post_id, "WFURL": f"{base}/api/capture/share", "WFHTTPMethod": "POST", "WFHTTPBodyType": "Form",
        "WFHTTPHeaders": {"Value": {"WFDictionaryFieldValueItems": [field("Authorization", text(f"Bearer {tok}"))]}, "WFSerializationType": "WFDictionaryFieldValue"},
        "WFFormValues": {"Value": {"WFDictionaryFieldValueItems": [
            field("file", shared_input, 5),
            field("url", shared_text),
            field("text", shared_text),
            field("user_context", text(OBJ, provided)),
            field("channel", text("shortcut"))]}, "WFSerializationType": "WFDictionaryFieldValue"}}},
    {"WFWorkflowActionIdentifier": "is.workflow.actions.notification", "WFWorkflowActionParameters": {
        "UUID": note_id, "WFNotificationActionTitle": "Jango Brain", "WFNotificationActionBody": "Saved. I'll read it in the background."}},
]
wf = {"WFWorkflowActions": actions, "WFWorkflowClientVersion": "2000", "WFWorkflowMinimumClientVersion": 900, "WFWorkflowMinimumClientRelease": 900,
      "WFWorkflowIcon": {"WFWorkflowIconStartColor": 431817727, "WFWorkflowIconGlyphNumber": 59511},
      "WFWorkflowImportQuestions": [], "WFWorkflowTypes": ["ActionExtension"],
      "WFWorkflowInputContentItemClasses": ["WFURLContentItem", "WFSafariWebPageContentItem", "WFArticleContentItem", "WFStringContentItem", "WFRichTextContentItem",
                                           "WFImageContentItem", "WFPDFContentItem", "WFGenericFileContentItem", "WFPhotoMediaContentItem", "WFAppStoreAppContentItem"]}
out_dir.mkdir(parents=True, exist_ok=True)
os.chmod(out_dir, 0o700)
raw = out_dir / "Save to Jango Brain (unsigned).shortcut"
raw.write_bytes(plistlib.dumps(wf, fmt=plistlib.FMT_BINARY))
os.chmod(raw, 0o600)
signed = out_dir / "Save to Jango Brain.shortcut"
signed.unlink(missing_ok=True)
r = subprocess.run(["shortcuts", "sign", "-m", "anyone", "-i", str(raw), "-o", str(signed)], capture_output=True, text=True)
if r.returncode == 0 and signed.exists():
    os.chmod(signed, 0o600)
    raw.unlink()
    print(f"signed shortcut: {signed}")
else:
    print(f"unsigned shortcut written to {raw}; signing failed: {(r.stderr or r.stdout).strip()[:300]}")


# ---------------------------------------------------------------------------------------------------------------------------
# Second shortcut: "Save Clipboard to The Oracle" - run it from the Home Screen / Spotlight / Back Tap / Action Button after COPYING an email.
clip_id, ask2_id, post2_id, note2_id = (str(uuid.uuid4()).upper() for _ in range(4))
clip_ref = text(OBJ, {"{0, 1}": {"OutputName": "Clipboard", "OutputUUID": clip_id, "Type": "ActionOutput"}})
ask2_ref = text(OBJ, {"{0, 1}": {"OutputName": "Provided Input", "OutputUUID": ask2_id, "Type": "ActionOutput"}})
actions2 = [
    {"WFWorkflowActionIdentifier": "is.workflow.actions.getclipboard", "WFWorkflowActionParameters": {"UUID": clip_id}},
    {"WFWorkflowActionIdentifier": "is.workflow.actions.ask", "WFWorkflowActionParameters": {
        "UUID": ask2_id, "WFAskActionPrompt": "Why am I saving this? (optional - leave blank to skip)", "WFInputType": "Text"}},
    {"WFWorkflowActionIdentifier": "is.workflow.actions.downloadurl", "WFWorkflowActionParameters": {
        "UUID": post2_id, "WFURL": f"{base}/api/capture/share", "WFHTTPMethod": "POST", "WFHTTPBodyType": "Form",
        "WFHTTPHeaders": {"Value": {"WFDictionaryFieldValueItems": [field("Authorization", text(f"Bearer {tok}"))]}, "WFSerializationType": "WFDictionaryFieldValue"},
        "WFFormValues": {"Value": {"WFDictionaryFieldValueItems": [
            field("text", clip_ref), field("user_context", ask2_ref), field("channel", text("shortcut-clipboard"))]}, "WFSerializationType": "WFDictionaryFieldValue"}}},
    {"WFWorkflowActionIdentifier": "is.workflow.actions.notification", "WFWorkflowActionParameters": {
        "UUID": note2_id, "WFNotificationActionTitle": "The Oracle", "WFNotificationActionBody": "Saved what you copied. I'll read it in the background."}},
]
wf2 = {**wf, "WFWorkflowActions": actions2, "WFWorkflowTypes": ["NCWidget", "Watch"], "WFWorkflowInputContentItemClasses": ["WFStringContentItem"]}
raw2 = out_dir / "Save Clipboard to The Oracle (unsigned).shortcut"
raw2.write_bytes(plistlib.dumps(wf2, fmt=plistlib.FMT_BINARY))
os.chmod(raw2, 0o600)
signed2 = out_dir / "Save Clipboard to The Oracle.shortcut"
signed2.unlink(missing_ok=True)
r2 = subprocess.run(["shortcuts", "sign", "-m", "anyone", "-i", str(raw2), "-o", str(signed2)], capture_output=True, text=True)
if r2.returncode == 0 and signed2.exists():
    os.chmod(signed2, 0o600)
    raw2.unlink()
    print(f"signed shortcut: {signed2}")
else:
    print(f"clipboard shortcut unsigned: {(r2.stderr or r2.stdout).strip()[:300]}")
