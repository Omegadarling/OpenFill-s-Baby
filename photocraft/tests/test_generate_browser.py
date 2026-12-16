# SPDX-License-Identifier: Apache-2.0
"""The browser view's Generate mode, the context line without its checkbox-like square, and a Select
preview that waits while the artist works elsewhere.

The page is plain JavaScript: slices of its script run under Node with small stand-ins for the page.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "photocraft"), str(ROOT / "gimp-openfill")]

from openfill_photocraft import tips  # noqa: E402

PAGE = ROOT / "photocraft" / "openfill_photocraft" / "static" / "index.html"
STALE = "The document or selection changed. Use the updated preview and try again."

# Stand-ins for the page: every element exists, lists what is appended, and forgets it when its HTML is cleared.
PRELUDE = r"""
const assert=require('assert');
class El{constructor(id){this.id=id;this.hidden=false;this.disabled=false;this.dataset={};this.style={};this.children=[];
  this.attrs={};this.on={};this.textContent="";this.title="";this.value="";this._html="";this.placeholder="";this.src=""}
  get innerHTML(){return this._html} set innerHTML(v){this._html=v;this.children=[]}
  appendChild(c){this.children.push(c);return c} prepend(c){this.children.unshift(c)}
  querySelector(){return new El()} querySelectorAll(){return []} closest(){return this.parent||(this.parent=new El())}
  setAttribute(k,v){this.attrs[k]=v} addEventListener(type,fn){this.on[type]=fn}}
class Option extends El{constructor(t,v){super();this.textContent=t;this.value=v}}
const els={}, $=id=>els[id]||(els[id]=new El(id));
let focused=false;
const panels={}, document={querySelector:s=>panels[s]||(panels[s]=new El(s)),createElement:t=>new El(t),
  documentElement:new El('html'),hasFocus:()=>focused,hidden:false};
const window=new El('window');
"""


class GenerateBrowserTests(unittest.TestCase):
    def setUp(self):
        self.html = PAGE.read_text(encoding="utf-8")
        self.script = re.search(r"<script>(.*?)</script>", self.html, re.DOTALL).group(1)

    def test_multi_engine_has_a_picker_for_generate(self):
        self.assertIn('const engineModes=["generate","select","edit","remove"];', self.script)
        self.assertIn('<select id="engine-generate" aria-label="Generate engine">', self.html)
        self.assertIn('data-tip="engine.generate"', self.html)
        self.assertIn("engine.generate", tips.CONTROLS)
        self.assertLess(self.html.index('id="engine-generate"'), self.html.index('id="engine-select"'))
        # syncRoutes fills one picker per mode by its id: every mode in the list needs its element.
        for mode in json.loads(re.search(r"const engineModes=(\[[^\]]*\]);", self.script).group(1)):
            self.assertEqual(self.html.count(f'<select id="engine-{mode}"'), 1, mode)

    def part(self, start, end):
        return self.script[self.script.index(start) : self.script.index(end)]

    def run_node(self, code):
        node = shutil.which("node")
        if not node:
            self.skipTest("Node is required for JavaScript behavior checks")
        wrapped = PRELUDE + code + "\n"
        run = subprocess.run([node, "-e", wrapped], check=False, text=True, encoding="utf-8", capture_output=True)
        self.assertEqual(run.returncode, 0, run.stderr)

    # The page text

    def test_both_panels_say_the_same_while_the_preview_waits_for_the_artist(self):
        try:
            from openfill_photocraft.select_view import AWAY
        except ImportError:  # the native panel needs Tk; the page does not
            self.skipTest("Tk is unavailable")

        self.assertIn("const AWAY=" + json.dumps(AWAY) + ";", self.script)

    def test_joey_toggles_every_control_and_keeps_the_active_draft(self):
        self.assertIn('aria-controls="workspace"', self.html)
        self.assertIn('aria-keyshortcuts="Control+Alt+O"', self.html)
        self.assertLess(self.html.index('id="toggle-interface"'), self.html.index('id="workspace"'))
        self.assertLess(self.html.index('id="workspace"'), self.html.index('id="panel-sections"'))
        self.run_node(
            'let keyDown; document.addEventListener=(type, fn)=>{if(type==="keydown")keyDown=fn};\n'
            + self.part("const interfaceToggle =", 'window.addEventListener("hashchange"')
            + r"""
let modal=false, cancelled=0;
document.querySelector=()=>modal;
function endSelectionDrag(){cancelled++}
window.scrollTo=(_x,y)=>{window.scrollY=y};
window.scrollY=187;
const draft=$("prompt");
draft.value="Use both references.";
draft.isConnected=true;
draft.focus=()=>{document.activeElement=draft};
interfaceToggle.focus=()=>{document.activeElement=interfaceToggle;window.scrollY=0};
workspace.contains=el=>el===draft;
draft.focus();
function press(overrides={}) {
  let prevented=false;
  keyDown({code:"KeyO",ctrlKey:true,altKey:true,getModifierState:()=>false,
           preventDefault(){prevented=true},...overrides});
  return prevented;
}
for(const extra of [{isComposing:true},{defaultPrevented:true},{ctrlKey:false},{altKey:false},
                    {metaKey:true},{shiftKey:true},{code:"KeyP"},{getModifierState:()=>true}]) {
  assert(!press(extra));assert(!workspace.hidden);
}
modal=true;assert(!press());modal=false;
assert(press());assert(workspace.hidden);assert.strictEqual(cancelled,1);
assert.strictEqual(document.activeElement,interfaceToggle);
assert.strictEqual(interfaceToggle.attrs["aria-expanded"],"false");
assert(press({repeat:true}));assert(workspace.hidden);
interfaceToggle.onclick();
assert(!workspace.hidden);assert.strictEqual(interfaceToggle.attrs["aria-expanded"],"true");
assert.strictEqual(document.activeElement,draft);
assert.strictEqual(draft.value,"Use both references.");assert.strictEqual(window.scrollY,187);
interfaceToggle.onclick();assert(workspace.hidden);
assert(press());assert(!workspace.hidden);
"""
        )

    def test_generate_is_the_first_mode_and_the_page_still_opens_on_edit(self):
        modes = re.findall(r'data-mode="([^"]+)"', self.html.split("<script>")[0])
        self.assertEqual(modes, ["generate", "select", "fill", "remove"])
        self.assertIn('<button data-mode="generate" data-tip="mode.generate">Generate</button>', self.html)
        self.assertIn('<button data-mode="fill" class="on" data-tip="mode.fill">Edit</button>', self.html)
        self.assertIn('setMode("fill");', self.script)

    def test_every_tip_key_is_known(self):
        allowed = set(tips.CONTROLS) | {"mode.generate", "go.generate"}
        keys = set(re.findall(r'data-tip="([^"]+)"', self.html))
        self.assertIn("mode.generate", keys)
        self.assertEqual(keys - allowed, set())

    def test_go_labels_and_placeholders_know_generate(self):
        self.assertIn('generate:"Generate"', self.part("const GO=", "const PH="))
        self.assertIn('generate:"Describe the picture you want."', self.part("const PH=", "const NO_SEL"))
        self.assertIn('await post("/api/"+kind, body)', self.script)

    # The page's behaviour under Node

    def test_generate_is_a_mode_of_its_own_on_both_engines(self):
        code = (
            self.part("const GO=", "const NO_SEL")
            + r"""
let mode="fill", note=null, inventoryReady=true, models=[1], advice={}, quickRemove="x", remoteFibo=true, doc=null;
const lit={};
const segPick=(box,btn)=>{lit[box.id]=btn&&btn.selector};
$("modes").querySelector=s=>({selector:s});$("edit-tools").querySelector=s=>({selector:s});
function tick(){return Promise.resolve()} function loadModels(){} function tipSelects(){} function fillSelect(){}
function drawReferences(){} function loadReferences(){}
function updateSize(){}
const target="image", sel=null;
""" + self.part("function needsSize()", "function sizeInputs()") + r"""
function context(){} function presets(){} function selectPreview(){}
"""
            + self.part("function setMode(m)", "const sections = new Map")
            + r"""
function shown(){
  assert.equal(mode,"generate"); assert.equal(lit.modes,'[data-mode="generate"]');
  for(const id of ["edit-tools","select-box","remove-scene-row","remove-text","remove-cast-row","expand-box","advanced","target-row"])
    assert.equal($(id).hidden,true,id);
  assert.equal($("prompt").hidden,false); assert.equal($("model-options").hidden,false);
  assert.equal(document.querySelector('[data-panel="references"]').hidden,false);
  assert.equal(document.querySelector('[data-panel="generation"]').hidden,true);
  assert.equal($("prompt").placeholder,PH.generate); assert.equal($("go").textContent,"Generate");
  assert.equal($("model").attrs["aria-label"],"Model");
}
setMode("generate"); shown();
assert.equal($("create-box").hidden,false);              // no image open: the size row shows
setMode(mode); shown();                                   // what tick() does when the engine kind changes
remoteFibo=false; setMode(mode); shown();                 // and on the managed engine
doc={name:"cat.png",width:20,height:10}; sizeRow();       // an image opened: a new layer, so no size
assert.equal($("create-box").hidden,true);
doc=null; sizeRow(); assert.equal($("create-box").hidden,false);
setMode("select"); assert.equal($("create-box").hidden,true);
assert.equal(document.querySelector('[data-panel="references"]').hidden,true);
setMode("fill"); assert.equal(document.querySelector('[data-panel="references"]').hidden,false);
remoteFibo=true; setMode("txt2img"); assert.equal(mode,"fill"); // Create still folds into Edit there
setMode("txt2img"); remoteFibo=false; setMode("txt2img"); assert.equal($("create-box").hidden,false); assert.equal($("target-row").hidden,false);
"""
        )
        self.run_node(code)

    def creation_script(self):
        return (
            r"""
let mode="generate", busy=false, sel=null, doc=null, variations=2, target="image";
let backendSource="src-1", remoteFibo=false, lastSeq=0;
const said=[], posted=[], sizes=[];
const say=(t,k)=>{if(t)said.push([t,k])};
let lookup=async()=>({width:1440,height:720,step:16,megapixels:1.0368,minMP:1.05,maxMP:4.19,model:"Klein"});
const post=(path,body)=>{
  if(path==="/api/generate/size"){sizes.push(body);return lookup(body)}
  posted.push([path,body]);return Promise.resolve({});
};
function submitSelection(){throw new Error("not in Generate")}
let models=[{id:"flux3-klein",generateReferenceLimit:1,installed:true,runnable:true,capabilities:["txt2img"]}];
const openSection=name=>assert.equal(name,"references");
function segPick(){}
"""
            + self.part("function usable()", "function removalChoices")
            + self.part("const referenceLists =", "function referenceNote")
            + self.part('$("vars").onclick', 'const H3_IMAGE_ID =')
            + self.part("function sizeRow()", "const sections = new Map")
            + self.part("const generationDirty", '$("cancel").onclick')
            + r"""
referenceLists.fill.rows=[{id:"edit"}];
referenceLists.generate.ready=true;
$("model").value="flux3-klein";
$("prompt").value=" a red fox in snow ";
$("size-ratio").value="2:1";
$("size-mp").value="1";
"""
        )

    def test_go_needs_a_description_and_posts_the_generate_job(self):
        self.run_node(self.creation_script() + r"""
(async()=>{
$("prompt").value="   ";
await $("go").onclick();
assert.deepEqual(said,[["Describe the picture first.","bad"]]); assert.deepEqual(posted,[]); assert.deepEqual(sizes,[]);
$("prompt").value=" a red fox in snow ";
$("vars").onclick({target:{closest:()=>({textContent:"5"})}});
await $("go").onclick();
const body={prompt:"a red fox in snow",negative:"",width:1440,height:720,ratio:"2:1",megapixels:"1",
            variations:5,seed:-1,model:"flux3-klein",engineSource:"src-1"};
assert.deepStrictEqual(posted,[["/api/generate",body]]);
assert.deepStrictEqual(sizes,[{kind:"generate",model:body.model,prompt:"",ratio:"2:1",megapixels:"1",
                              engineSource:"src-1",referenceCount:0}]);
assert.equal($("size-px").textContent,"1440 × 720 px · 1.04 MP");
assert.equal($("size-guide").textContent,"Klein · 1.05–4.19 MP · Multiples of 16 px");
sizeRow(); sizeRow(); $("prompt").oninput(); assert.equal(sizes.length,1);
sel=[1,2,30,40]; posted.length=0; await $("go").onclick();
assert.deepStrictEqual(posted,[["/api/generate",body]]); assert.equal(sizes.length,1);
referenceLists.generate.rows=[{id:"gen"}]; posted.length=0; await $("go").onclick();
assert.deepStrictEqual(posted,[["/api/generate",{...body,useReferences:true}]]);
assert.equal(sizes[1].referenceCount,1);
referenceLists.generate.rows.push({id:"too-many"}); posted.length=0; await $("go").onclick();
assert.deepStrictEqual(posted,[]);
models[0].generateReferenceLimit=0; await $("go").onclick(); assert.deepStrictEqual(posted,[]);
referenceLists.generate.rows=[]; referenceLists.generate.pending=true; await $("go").onclick();
assert.deepStrictEqual(posted,[]);
})().catch(e=>{console.error(e);process.exitCode=1});
""")

    def test_standard_aspects_and_mp_are_editable(self):
        form = self.html.split('id="size-fields"', 1)[1].split('id="target-row"', 1)[0]
        self.assertIn('for="size-mp"', form)
        self.assertRegex(form, r'id="size-mp"[^>]*inputmode="decimal"[^>]*value="1"')
        self.assertIn('id="size-ratio"', form)
        wide = ["5:4", "4:3", "3:2", "16:10", "16:9", "2:1", "21:9", "2.39:1", "3:1", "4:1"]
        options = re.findall(r'<option(?: value="([^"]+)")?>([^<]+)</option>', form)
        self.assertEqual([k or v for k, v in options], ["1:1"] + wide + [":".join(r.split(":")[::-1]) for r in wide])

    def test_preview_tracks_automatic_and_ignores_old_jobs_or_invalid_sizes(self):
        self.run_node(self.creation_script() + r"""
(async()=>{
const pending=[];
lookup=()=>new Promise((resolve,reject)=>pending.push({resolve,reject}));
$("model").value="openfill-auto-generate";
for(const value of ["", "-1", "0", ".", "1.2.3", "NaN", "Infinity"]){
  $("size-mp").value=value; $("size-mp").oninput(); await $("go").onclick();
  assert.equal($("size-mp").attrs["aria-invalid"],"true");
}
assert.deepEqual(posted,[]); assert.deepEqual(sizes,[]);
$("size-mp").value="1,5"; $("size-mp").oninput();
sizeRow(); sizeRow();
const first=$("go").onclick();
assert.equal(sizes[0].megapixels,"1.5"); assert.equal(sizes[0].prompt,"a red fox in snow");
$("prompt").value="  tall poster "; $("prompt").oninput();
$("size-ratio").value="9:16"; $("size-ratio").onchange();
backendSource="src-2";
const next=$("go").onclick(); await $("go").onclick();
assert.equal(pending.length,2); assert.equal(sizes[1].engineSource,"src-2");
assert.equal(sizes[1].ratio,"9:16"); assert.equal(sizes[1].prompt,"tall poster");
pending[1].resolve({width:928,height:1632,step:32,model:"Poster",megapixels:1.514,minMP:1.05,maxMP:4.19});
await next;
pending[0].resolve({width:1440,height:720}); await first;
assert.equal(posted.length,1);
assert.equal(posted[0][1].width,928); assert.equal(posted[0][1].height,1632);
assert.equal($("size-px").textContent,"928 × 1632 px · 1.51 MP");
$("size-mp").value="2"; const failed=$("go").onclick(); pending[2].reject(new Error("Model unavailable"));
await failed; assert.equal($("size-px").textContent,"Model unavailable"); assert.equal(posted.length,1);
const retry=$("go").onclick();
pending[3].resolve({width:1536,height:2720,step:32,model:"H3",megapixels:4.18,minMP:4.19,maxMP:4.19});
await retry; assert.equal(posted.length,2);
assert.equal($("size-guide").textContent,"H3 · 4.19 MP · Multiples of 32 px");
})().catch(e=>{console.error(e);process.exitCode=1});
""")

    def test_layer_bounds_override_size_and_legacy_create_uses_the_preview(self):
        self.run_node(self.creation_script() + r"""
(async()=>{
doc={width:22,height:40}; sel=[0,0,11,25];
$("size-mp").value=""; sizeRow(); await $("go").onclick();
assert.equal($("size-fields").hidden,true);
assert.equal(posted[0][1].width,0);
assert(!("ratio" in posted[0][1])); assert(!("megapixels" in posted[0][1]));
mode="txt2img"; target="layer"; sizeRow(); await $("go").onclick();
assert.equal($("size-fields").hidden,true); assert.equal($("target-row").hidden,false);
assert.equal(posted[1][1].height,0); assert.deepEqual(sizes,[]);
target="image"; $("size-mp").value="1"; sizeRow(); await $("go").onclick();
assert.equal($("size-fields").hidden,false); assert.equal(sizes[0].kind,"txt2img");
assert.equal(posted[2][0],"/api/txt2img"); assert.equal(posted[2][1].width,1440);
assert.equal(posted[2][1].height,720); assert.equal(posted[2][1].target,"image");
})().catch(e=>{console.error(e);process.exitCode=1});
""")

    def test_generate_lists_only_text_to_image_models_and_keeps_its_own_pick(self):
        code = (
            r"""
let mode="generate", remoteFibo=false, autoEdit=true, editAuto=true, activeId="qwen", removal="", busy=false, comfy=true;
let generateId="", generateDefault="";
const AUTO_EDIT="openfill-auto-edit", H3_IMAGE_ID="remote-minimax-h3-image";
const ready={installed:true,runnable:true};
let models=[
  {id:"fill-a",name:"Fill A",capabilities:["fill"],...ready},
  {id:"klein",name:"Klein",capabilities:["fill","txt2img"],...ready},
  {id:"qwen",name:"Qwen",capabilities:["edit","txt2img"],...ready},
  {id:"lama",name:"LaMa",capabilities:["remove"],...ready},
  {id:"absent",name:"Absent",capabilities:["txt2img"],installed:false,runnable:true},
  {id:"hidden",name:"Hidden",capabilities:["txt2img"],visible:false,...ready}];
function removalChoices(){return []} function showRemovalGuide(){} function autoWaiting(){return false}
function drawReferences(){} function selectButtons(){}
function referenceLimit(){return 0} function referenceBlocked(){return false}
"""
            + self.part("function usable()", "function removalChoices")
            + self.part("function fillSelect()", "function setupCard")
            + r"""
const offered=()=>$("model").children.filter(o=>o.value&&o.value!=="__manage").map(o=>o.value);
fillSelect();
assert.deepEqual(offered(),["klein","qwen"]);              // no Automatic, no removal model, nothing missing or hidden
assert.equal($("model").value,"klein");                     // the first one: the Edit model is not Generate's pick
assert.equal($("go").disabled,false);
generateDefault="qwen"; fillSelect(); assert.equal($("model").value,"qwen");
generateId="klein"; fillSelect(); assert.equal($("model").value,"klein");     // the artist's pick wins
generateId="gone"; fillSelect(); assert.equal($("model").value,"qwen");       // not offered any more: the default
generateDefault="gone"; fillSelect(); assert.equal($("model").value,"klein"); // neither offered: the first
models=models.filter(r=>r.id==="hidden"||!(r.capabilities||[]).includes("txt2img")); fillSelect();
assert.deepEqual(offered(),[]); assert.equal($("go").disabled,true);
assert.equal($("model").children[0].textContent,"No visible models");   // one can generate, but it is hidden
models=models.filter(r=>r.id!=="hidden"); fillSelect();                 // Edit and Remove models only
assert.equal($("model").children[0].textContent,"No models installed"); // none of them makes a picture from text
models.push({id:"kf",name:"KF",capabilities:["txt2img"],missing_models:["x.safetensors"],...ready},
  {id:"kn",name:"KN",capabilities:["txt2img"],missing_nodes:["SomeNode"],...ready}); fillSelect();
assert.deepEqual(offered(),[]);
assert.equal($("model").children[0].textContent,"No models installed"); // installed, but a file or a node is missing
models=models.filter(r=>r.id!=="kf"&&r.id!=="kn");
mode="fill"; models.push({id:"klein",name:"Klein",capabilities:["fill","txt2img"],...ready}); fillSelect();
assert.equal(offered()[0],AUTO_EDIT);                       // Edit keeps its Automatic
models[models.length-1].visibleModes=["generate"];
fillSelect(); assert.ok(!offered().includes("klein"));
mode="generate"; fillSelect(); assert.ok(offered().includes("klein"));
mode="txt2img"; fillSelect(); assert.ok(offered().includes("klein"));
mode="remove"; assert.ok(!usable().some(row=>row.id==="klein"));
mode="expand"; assert.ok(!usable().some(row=>row.id==="klein"));
"""
        )
        self.run_node(code)

    def test_reference_requests_are_isolated_between_modes_and_ignore_stale_polls(self):
        code = (
            r"""
let mode="generate", busy=false;
const models=[
  {id:"no-refs",generateReferenceLimit:0},
  ...[["studio",3,["generate"]],["hidden",8,["edit"]],["studio-magic",9,null]].map(
    ([id,limit,visibleModes])=>({id,visibleModes,installed:true,runnable:true,capabilities:["txt2img"],
      generateReferenceLimit:limit,generateReferenceSyntax:"Photo N",max_references:2,reference_syntax:"Target N"}))];
function updateSize(){}
const TIPS={controls:{}}, posts=[], pending=[], results=[];
El.prototype.append=El.prototype.appendChild;
El.prototype.replaceChildren=function(...children){this.children=children};
class File {constructor(name){this.name=name}}
class FileReader {readAsDataURL(file){this.result="data:image/png;base64,"+file.name;this.onload()}}
const get=path=>new Promise(resolve=>pending.push({path,resolve}));
const post=(path,body)=>{posts.push([path,body]);return results.shift()};
"""
            + self.part("function usable()", "function removalChoices")
            + self.part("const referenceLists =", "const referenceDropzone")
            + r"""
(async()=>{
  $("model").value="openfill-auto-generate";
  assert.equal(referenceLimit(),3);
  $("model").value="studio";
  let gen=loadReferences();
  assert.equal(pending[0].path,"/api/references?mode=generate");
  mode="fill"; const edit=loadReferences();
  assert.equal(pending[1].path,"/api/references");
  pending[1].resolve([{id:"e",name:"edit.png"}]); await edit;
  pending[0].resolve([]); await gen;
  const text=()=>$("reference-list").children[0].children[0].textContent;
  assert.equal(text(),"Target 2  edit.png");
  mode="generate";
  const stale=loadReferences();
  const one={name:"a.png",id:"1"}, two={name:"b.png",id:"2"};
  results.push([one],[one,two]);
  const adding=addReferenceFiles([new File("a.png"),new File("b.png")]);
  assert.equal(referenceBlocked(),true);
  mode="fill"; drawReferences(); await adding;
  assert.deepStrictEqual(posts.map(x=>x[1].mode),["generate","generate"]);
  assert.equal(text(),"Target 2  edit.png");
  mode="generate"; pending[2].resolve([]); await stale; drawReferences();
  assert.equal(text(),"Photo 1  a.png");
  assert.equal($("clear-references").hidden,false);
  $("model").value="no-refs"; drawReferences();
  assert.equal($("go").disabled,true); assert.ok($("reference-note").textContent);
  results.push([two,one],[]);
  moveReference(0,1); await Promise.resolve();
  assert.deepStrictEqual(posts.at(-1),["/api/references/order",{ids:["2","1"],mode:"generate"}]);
  await $("clear-references").onclick();
  assert.deepStrictEqual(posts.at(-1),["/api/references/clear",{mode:"generate"}]);
  assert.equal($("go").disabled,false);
  assert.equal(referenceLists.fill.rows[0].id,"e");
})().catch(error=>{console.error(error);process.exit(1)});
"""
        )
        self.run_node(code)

    def test_visibility_controls_and_updates_only_offer_supported_modes(self):
        code = (
            self.part("const esc=", "const short=")
            + self.part("const modeNames =", '$("installed").onchange')
            + r"""
const row={id:"fox",name:"Fox <model>",supportedModes:["generate","edit"],visible:true};
assert.ok(visibilityControls(row).includes("Fox &lt;model&gt;"));
assert.deepStrictEqual(visibilityChange(row,"scope"),{id:"fox",modes:["generate","edit"]});
assert.deepStrictEqual(visibilityChange(row,"global",false),{id:"fox",visible:false});
row.visible=false;
assert.deepStrictEqual(visibilityChange(row,"scope"),{id:"fox",modes:[]});
row.visibleModes=["generate"];
const html=visibilityControls(row);
assert.ok(html.includes('value="generate"')&&html.includes('value="edit"')&&!html.includes('value="remove"'));
assert.deepStrictEqual(visibilityChange(row,"edit",true),{id:"fox",modes:["generate","edit"]});
assert.deepStrictEqual(visibilityChange(row,"generate",false),{id:"fox",modes:[]});
assert.deepStrictEqual(visibilityChange(row,"scope"),{id:"fox",visible:true});
row.visibleModes=[];
assert.deepStrictEqual(visibilityChange(row,"scope"),{id:"fox",visible:false});
"""
        )
        self.run_node(code)

    def test_the_setup_card_in_generate_is_about_text_to_image_models(self):
        code = (
            r"""
let mode="generate", models=[], TIPS={controls:{}}, generateNone=null, remoteFibo=false;
const TEXTURE_REMOVAL="photocraft-texture", H3_IMAGE_ID="h3";
const svg=()=>"", short=n=>n, C={warn:"#fa0",accent:"#08f"}; function applyTips(){} function openSection(){}
"""
            + self.part("const esc=", "const short=")
            + self.part("function usable()", "function removalChoices")
            + self.part("function setupCard(s)", "function fmt(s)")
            + r"""
const s={comfyReady:true,remoteFibo:false}, card=$("setup"), ready={installed:true,runnable:true};
models=[{id:"a",capabilities:["fill","edit"],...ready},{id:"l",capabilities:["remove"],...ready}];
generateNone=["No model for Generate","None <b>here</b>"];       // the words that came with the model list
setupCard(s);
assert.equal(card.hidden,false); assert.ok(card.innerHTML.includes("No model for Generate"));
assert.ok(card.innerHTML.includes("None &lt;b&gt;here&lt;/b&gt;"));  // shown as text
generateNone=null; TIPS.generateNone=["From the tips","Tips words"]; setupCard(s);
assert.ok(card.innerHTML.includes("Tips words"));                  // an older answer without them: the tips' words
models.push({id:"k",capabilities:["txt2img"],missing_models:["x.safetensors"],...ready}); setupCard(s);
assert.equal(card.hidden,false);                                   // a model with a file missing cannot generate
models.push({id:"n",capabilities:["txt2img"],missing_nodes:["SomeNode"],...ready}); setupCard(s);
assert.equal(card.hidden,false);
models.push({id:"cat",capabilities:["txt2img"],installed:false,runnable:true},
  {id:"old",capabilities:["txt2img"],installed:true,runnable:false}); setupCard(s);
assert.equal(card.hidden,false);                                   // nor one that is not installed, or cannot run here
models.push({id:"h",capabilities:["txt2img"],visible:false,...ready}); setupCard(s);
assert.equal(card.hidden,true);                                    // a hidden one can: the menu says so instead
mode="fill"; setupCard(s); assert.equal(card.hidden,true);         // Edit has its model
models=models.filter(r=>!(r.capabilities||[]).includes("fill")); setupCard(s);
assert.equal(card.hidden,false); assert.ok(card.innerHTML.includes("No models installed"));
assert.ok(card.innerHTML.includes("LaMa and DreamShaper 8"));      // Edit's card is the one it had
mode="generate"; setupCard(s); assert.equal(card.hidden,true);
mode="fill"; setupCard(s); assert.equal(card.hidden,false);
mode="select"; setupCard(s); assert.equal(card.hidden,true);       // Select needs no engine model
"""
        )
        self.run_node(code)

    def test_the_setup_cards_words_are_taken_from_the_model_lists_answer(self):
        from openfill_photocraft import generate

        words = json.dumps(
            {"title": generate.NO_MODELS_TITLE, "managed": generate.NO_MODELS, "server": generate.NO_MODELS_SERVER}
        )
        code = (
            r"""
let mode="generate", backendSource="src-1", inventoryReady=false, models=[], removalScenes=[], autoEdit=false;
let generateDefault="", generateNone=null, modelTips={}, generateTips={}, remoteFibo=true, answer=null;
const WORDS="""
            + words
            + r""", layout={collapsed:["models"]};
let TIPS={controls:{},generateNone:[WORDS.title,WORDS.managed]};
const TEXTURE_REMOVAL="photocraft-texture", H3_IMAGE_ID="h3", C={warn:"#fa0",accent:"#08f"};
const get=async()=>answer, svg=()=>"", short=n=>n;
function fillSelect(){} function tipSelects(){} function applyTips(){} function openSection(){}
"""
            + self.part("const esc=", "const short=")
            + self.part("function usable()", "function removalChoices")
            + self.part("async function loadModels()", "const inst=models.filter(r=>r.installed)")
            + "}\n"
            + self.part("function setupCard(s)", "function fmt(s)")
            + r"""
const s={comfyReady:true,remoteFibo:true}, card=$("setup");
const rows=[{id:"a",capabilities:["fill","edit"],installed:true,runnable:true}];
const own=text=>esc(text.split(". ").slice(1).join(". "));   // what only that kind of engine's card says
assert.ok(own(WORDS.server).length>10&&own(WORDS.managed).length>10&&own(WORDS.server)!==own(WORDS.managed));
(async()=>{
  answer={source:"src-1",rows,generateNone:[WORDS.title,WORDS.server]};
  await loadModels(); setupCard(s);
  assert.equal(card.hidden,false); assert.ok(card.innerHTML.includes(esc(WORDS.server)));
  answer={source:"another",rows,generateNone:[WORDS.title,"Another engine's words"]};
  await loadModels(); setupCard(s);
  assert.ok(card.innerHTML.includes(esc(WORDS.server)));       // an answer for another engine is not taken
  answer={source:"src-1",rows};                               // an answer without the words: the tips' own
  await loadModels(); setupCard(s);
  assert.ok(card.innerHTML.includes(esc(WORDS.managed))); assert.ok(!card.innerHTML.includes(own(WORDS.server)));
})().catch(error=>{console.error(error);process.exit(1)});
"""
        )
        self.run_node(code)

    def test_in_generate_the_menu_and_variations_show_generates_tips(self):
        code = (
            r"""
let mode="generate", removalScenes=[];
let TIPS={controls:{model:"MODEL",method:"METHOD",variations:"VARS","variations.generate":"VARS-GEN",
  "go.generate":"GO-GEN","go.fill":"GO-FILL","go.remove":"GO-REMOVE","remove.kind":"KIND"},manage:"MANAGE"};
let modelTips={m:"EDIT ADVICE"}, generateTips={m:"GENERATE ADVICE"};
const options=[{value:"m",title:""},{value:"__manage",title:""}];
$("model").options=options; $("model").value="m";
$("remove-scene").options=[]; $("remove-scene").selectedOptions=[];
for(const id of ["s-fibo_edit_mode","s-fibo_context_mode"])$(id).selectedOptions=[];
"""
            + self.part("function tipSelects()", 'get("/api/tips")')
            + r"""
const vars=document.querySelector('[data-tip="variations"]');
function shows(model,variations,go){
  assert.equal(options[0].title,model); assert.equal(options[1].title,"MANAGE");
  assert.equal($("model").title,"MODEL\n\n"+model); assert.equal(vars.title,variations); assert.equal($("go").title,go)}
tipSelects(); shows("GENERATE ADVICE","VARS-GEN","GO-GEN");
mode="fill"; tipSelects(); shows("EDIT ADVICE","VARS","GO-FILL");
mode="generate"; tipSelects(); shows("GENERATE ADVICE","VARS-GEN","GO-GEN");
generateTips={}; tipSelects(); assert.equal(options[0].title,"");   // a model without a Generate tip shows none, not Edit's
mode="remove"; tipSelects(); assert.equal($("model").title,"METHOD\n\nEDIT ADVICE"); assert.equal(vars.title,"VARS");
"""
        )
        self.run_node(code)

    def test_context_line_texts_and_no_neutral_icon(self):
        code = (
            self.part("const ICON=", "const GO=")
            + r"""
const NO_SEL="n", REMOVE_SELECTION="r";
let pc={connected:true}, mode="generate", doc=null, sel=null, target="image", note=null;
"""
            + self.part("function baseContext()", "// LaMa and MAT")
            + r"""
assert.deepEqual(baseContext()[0],"Makes a new image");
doc={name:"cat.png",width:2000,height:1500};
assert.equal(baseContext()[0],"cat.png · new layer, 2000 × 1500 px");
sel=[10,20,300,200];
assert.equal(baseContext()[0],"cat.png · new layer in the selection (300 × 200 px)");
context();
assert.equal($("ctx-icon").innerHTML,""); assert.equal($("ctx-icon").hidden,true);
assert.equal($("ctx-text").textContent,"cat.png · new layer in the selection (300 × 200 px)");
for(const m of ["select","fill","remove","txt2img","expand"]){mode=m;context();assert.equal($("ctx-icon").hidden,true,m);assert.equal($("ctx-icon").innerHTML,"",m)}
mode="select"; pc.selectionPercent="1.6%"; context();
assert.equal($("ctx-text").textContent,"cat.png · selection 300 × 200 px · 1.6% selected");
note={text:"Something failed.",kind:"bad",base:baseContext()[0]}; context();
assert.equal($("ctx-icon").hidden,false); assert.ok($("ctx-icon").innerHTML.startsWith("<svg"));
assert.equal($("ctx-text").textContent,"Something failed.");
note=null; pc={connected:false}; context();
assert.equal($("ctx-icon").hidden,false); assert.ok($("ctx-icon").innerHTML.includes("circle"));   // info stays
"""
        )
        self.run_node(code)

    def test_select_preview_waits_while_the_artist_is_away(self):
        code = (
            r"""
let layout={collapsed:[]}, pc={}, sel=null, pendingVariations=false, busy=false, mode="select";
let selectKey="", fetchingKey="", retryPreview=0;
const said=[], posted=[]; let fail=null;
const say=(t,k)=>said.push(t);
const post=(path,body)=>{posted.push(body.key);if(fail){const e=fail;fail=null;return Promise.reject(e)}return Promise.resolve({image:"AAAA",key:body.key,maskShown:false})};
class Image{decode(){return Promise.resolve()}}
function endSelectionDrag(){} function selectButtons(){}
$("select-image").hidden=true;
"""
            + self.part("let selectDocument=", "// The two options both panels share")
            + r"""
const html=document.documentElement, img=$("select-image"), STALE_TEXT=STALE_JSON;
(async()=>{
  assert.equal(STALE,STALE_TEXT);
  const hint=$("select-placeholder"), settle=()=>new Promise(done=>setTimeout(done,0));
  pc={documentKey:"k1",document:{name:"a.png",width:10,height:10}};
  await selectPreview(); await selectPreview();
  assert.deepEqual(posted,[]);                                        // away: not even the first picture is read
  assert.equal(hint.hidden,false); assert.equal(hint.textContent,AWAY);
  html.on.mouseenter(); await settle();                               // at the page: read at once, not at the next tick
  assert.deepEqual(posted,["k1"]); assert.equal(img.hidden,false); assert.equal(selectKey,"k1");
  html.on.mouseleave();
  pc={...pc,documentKey:"k2"};                                        // a layer deleted in PhotoCraft
  await selectPreview(); await selectPreview();
  assert.deepEqual(posted,["k1"]);                                    // nothing is read while away
  assert.equal(img.hidden,false); assert.equal(selectKey,"");         // the old picture stays, clicks on it are refused
  html.on.mouseenter(); await settle();                               // back at the page
  assert.deepEqual(posted,["k1","k2"]); assert.equal(selectKey,"k2");
  window.on.blur(); pc={...pc,documentKey:"k3"};                      // PhotoCraft brought over the page with the keyboard:
  await selectPreview(); assert.equal(posted.length,2);               // away, although no mouseleave came
  html.on.mousemove(); html.on.mouseleave(); await selectPreview(); assert.equal(posted.length,2);
  focused=true; await selectPreview(); assert.deepEqual(posted.slice(-1),["k3"]);   // focus counts too
  pc={...pc,documentKey:"k4"}; fail=new Error(STALE_TEXT); await selectPreview();
  assert.deepEqual(said,[]);                                          // a stale read is not shown
  const wait=retryPreview-Date.now(); assert.ok(wait>0&&wait<=700);   // and is read again soon, not on every tick
  const sent=posted.length; await selectPreview(); assert.equal(posted.length,sent);
  retryPreview=0;
  pc={...pc,documentKey:"k5"}; fail=new Error("PhotoCraft is not answering."); await selectPreview();
  assert.deepEqual(said,["PhotoCraft is not answering."]); assert.ok(retryPreview>Date.now());
  retryPreview=0; focused=false;
  pc={documentKey:"k6",document:{name:"b.png",width:10,height:10}};  // another document, the artist still in PhotoCraft
  const before=posted.length; await selectPreview();
  assert.equal(posted.length,before); assert.equal(img.hidden,true); assert.equal(hint.textContent,AWAY);
  focused=true; await selectPreview(); assert.deepEqual(posted.slice(-1),["k6"]); assert.equal(selectKey,"k6");
  focused=false;
  pc={...pc,documentKey:"k7"}; await selectPreview(true);             // the overlay asked for: read
  assert.deepEqual(posted.slice(-1),["k7"]);
})().catch(e=>{console.error(e);process.exit(1)});
""".replace("STALE_JSON", json.dumps(STALE))
        )
        self.run_node(code)


if __name__ == "__main__":
    unittest.main()
