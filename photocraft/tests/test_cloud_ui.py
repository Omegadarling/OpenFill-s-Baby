# SPDX-License-Identifier: Apache-2.0
"""Exercise the cloud switches without starting an editor or contacting a provider."""

import io
import json
import re
import shutil
import subprocess
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT), str(ROOT.parent / "gimp-openfill")]

from openfill_photocraft import web  # noqa: E402


def status():
    return {
        "enabled": False,
        "can_save": True,
        "allow_images": False,
        "providers": {
            "fal": {
                "name": "fal.ai",
                "env": "FAL_KEY",
                "configured": True,
                "enabled": False,
                "source": "saved",
            }
        },
    }


class CloudPanelTests(unittest.TestCase):
    def setUp(self):
        self.service = SimpleNamespace(
            app=object(), cloud_status=Mock(return_value=status()), configure_cloud=Mock(return_value=status())
        )
        self.api = web.Api(self.service)

    def request(self, method, body=None, auth=True):
        handler = object.__new__(web.make_handler(self.api))
        handler.path = "/api/cloud"
        packet = json.dumps(body or {}).encode()
        handler.rfile = io.BytesIO(packet)
        handler.headers = {"X-OpenFill-Key": self.api.key if auth else "", "Content-Length": str(len(packet))}
        handler._send = Mock()
        getattr(handler, "do_" + method)()
        return handler._send.call_args.args[:2]

    def test_session_key_required_for_both_methods(self):
        for method in ("GET", "POST"):
            self.assertEqual(self.request(method, auth=False)[0], 403)
        self.service.configure_cloud.assert_not_called()
        self.service.cloud_status.assert_not_called()

    def test_status_and_response_exclude_secrets(self):
        dirty = status()
        dirty["credential"] = "hidden"
        dirty["providers"]["fal"].update(protected="hidden", key="hidden")
        self.service.configure_cloud.return_value = self.service.cloud_status.return_value = dirty
        update = {"providers": {"fal": {"key": "private-value"}}}
        for method in ("GET", "POST"):
            code, data = self.request(method, update)
            self.assertEqual(code, 200)
            self.assertEqual(json.loads(data), status())
        self.service.configure_cloud.assert_called_once_with(update)

    def test_storage_errors_hide_detail(self):
        self.service.configure_cloud.side_effect = ValueError("bad key private-value")
        code, data = self.request("POST", {"providers": {"fal": {"key": "private-value"}}})
        self.assertEqual(code, 400)
        self.assertNotIn(b"private-value", data)

    def test_masked_native_input_is_one_shot(self):
        try:
            from openfill_photocraft import cloud_view
        except ImportError:
            self.skipTest("Tk is unavailable")
        view = Mock()
        enter = cloud_view.CloudView.enter
        with patch.object(cloud_view.simpledialog, "askstring", side_effect=[None, "    ", "  example  "]) as prompt:
            for _ in range(3):
                enter(view, "fal", "fal.ai")
            self.assertEqual(prompt.call_args.kwargs["show"], "*")
            view.change.assert_called_once_with("fal", key="example")
        with patch.object(cloud_view.messagebox, "askyesno", side_effect=[False, True]):
            cloud_view.CloudView.forget(view, "fal", "fal.ai")
            self.assertEqual(view.change.call_count, 1)
            cloud_view.CloudView.forget(view, "fal", "fal.ai")
            view.change.assert_called_with("fal", clear=True)
        data = status()
        self.assertIn("Off", cloud_view.summary(data))
        data.update(enabled=True)
        self.assertIn("Set up", cloud_view.summary(data))
        data["providers"]["fal"]["enabled"] = True
        self.assertIn("uploads off", cloud_view.summary(data))

    def test_browser_switches_and_key_dialog(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("Node is unavailable")
        page = (web.STATIC / "index.html").read_text("utf8")
        script = re.search(r"<script>(.*?)</script>", page, re.S).group(1)
        part = script[script.index("function cloudKey(") : script.index("function openTab(")]
        test = r"""
const assert = require("node:assert/strict");
class Element {
 constructor(){this.children=[];this.hidden=true;this.value="";this.nextElementSibling={cloneNode:()=>({})}}
 append(...children){this.children.push(...children)}
 replaceChildren(...children){this.children=children}
 setAttribute(name,value){this[name]=value}
 querySelectorAll(){return []}
 remove(){this.removed=true}
 close(){this.open=false}
 showModal(){this.open=true}
 focus(){}
}
const nodes={}, $=id=>nodes[id]??=new Element();
const document={createElement:()=>new Element(),body:new Element()};
const window={addEventListener(){},removeEventListener(){}};
const confirm=()=>true, get=async path=>{assert.equal(path,"/api/cloud");return state};
const sent=[];
async function post(path,values){
 assert.equal(path,"/api/cloud");sent.push(values);
 if(values.enabled===false)throw Error("bad-key-material");
 if(values.providers)Object.assign(state.providers.fal,values.providers.fal);
 else Object.assign(state,values);
 return state;
}
const state=STATUS;
""".replace("STATUS", json.dumps(status()))
        test += (
            part
            + r"""
(async()=>{
 await new Promise(resolve=>setImmediate(resolve));
 const master=$("cloud-enabled"), images=$("cloud-images");
 assert.equal(master.checked,false);
 assert.equal(images.checked,false);
 master.checked=true;await master.onchange();
 assert.deepEqual(sent.pop(),{enabled:true});
 images.checked=true;await images.onchange();
 assert.deepEqual(sent.pop(),{allow_images:true});
 function row(){return $("cloud-list").children[0].children[0].children}
 const provider=row()[0].children[0];
 provider.checked=true;await provider.onchange();
 assert.deepEqual(sent.pop(),{providers:{fal:{enabled:true}}});
 row()[1].onclick();
 const dialog=document.body.children[0], input=dialog.children[0].children[0].children[0];
 assert.equal(input.type,"password");assert.equal(input.autocomplete,"new-password");
 assert.equal(input.value,"");input.value="  example  ";
 dialog.children[0].children[1].children[1].onclick();
 assert.equal(input.value,"");assert(dialog.removed);
 await new Promise(resolve=>setImmediate(resolve));
 assert.deepEqual(sent.pop(),{providers:{fal:{key:"example"}}});
 row()[2].onclick();
 await new Promise(resolve=>setImmediate(resolve));
 assert.deepEqual(sent.pop(),{providers:{fal:{clear:true}}});
 master.checked=false;await master.onchange();
 assert.equal(master.checked,true);
 assert(!$("cloud-status").textContent.includes("bad-key-material"));
})().catch(err=>{console.error(err);process.exitCode=1});
"""
        )
        for args, data in ((["--check", "-"], script), (["-"], test)):
            result = subprocess.run(
                [node, *args], input=data, capture_output=True, text=True, encoding="utf8", check=False
            )
            self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
    unittest.main()
