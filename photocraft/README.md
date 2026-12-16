# OpenFill's Baby for PhotoCraft

In **Automatic**, removal compares the surface inside and alongside the selection to catch halos and excessive smoothing. Replacement edits check the immediate edge as well as the wider background. For a two-color change, name both colors and the parts to recolor. Single-color edits keep the smaller coverage limit.

In **Generate**, choose **New image** to set an aspect ratio and a target in megapixels. You can pick from 21 ratios, including 1:1, 3:2, 4:5, 16:9, 9:16 and 2.39:1. Enter a decimal such as 2.25. The preview shows the pixel dimensions and actual MP after fitting the chosen model. Generate on a layer still uses the canvas or selection.

Canvas puts movable controls over PhotoCraft. Click **Joey** or the **OpenFill** name to hide them. Click the small Joey logo to restore them. The **×** on the computer toolbar also hides the controls. Your prompt and toolbar positions stay in place, and jobs keep running.

Press **Ctrl+Alt+O** on Windows or Linux, or **Control+Option+O** on macOS. On Windows use the left Alt key. On Windows and macOS the shortcut also works from the PhotoCraft window launched by OpenFill. On Linux focus OpenFill first. The browser view remains available separately.

Open **Settings → Generation** for generation options. Use **Settings → Computer** to choose an engine. **Local setup** appears there for a managed local engine. If PhotoCraft is too small for Canvas, only Joey appears until the window is enlarged. Deliberately hidden controls stay hidden when you resize the editor.

Generate pictures, and select, edit, and remove objects in [PhotoCraft](https://github.com/storytold/photocraft), using [ComfyUI](https://github.com/comfyanonymous/ComfyUI).

**[Download the latest PhotoCraft installer](https://github.com/Omegadarling/OpenFill-s-Baby/releases/latest).** Choose the `openfill-photocraft-*.zip` asset and follow the instructions below for your platform.

The standard tools share the engine from [upstream OpenFill](https://github.com/beckettharriman/openfill). This fork adds a Generate mode that makes a picture from a description, WeVisOne-VL object selection, reference-guided editing with MiniMax H3 Image, Qwen Image 2.1 and FIBO 2.0, prompt-free removal with automatic method choice, saved ComfyUI servers, and movable toolbars with variation review.

[Archived browser screenshots and credits for 0.20.3](https://github.com/Omegadarling/OpenFill-s-Baby/blob/photocraft-v0.43.1/docs/screenshots/README.md#photocraft-0203)

## Optional cloud services for Automatic

Cloud services start **off**. The switch is independent of your shared ComfyUI server and Multi-engine settings.

1. Open **Engine → Cloud services → Set up…** in the desktop panel or browser companion.
2. Add a provider key and check the providers Automatic may use. On Windows, **Add key** saves a protected key for this user and OpenFill profile. **Forget** removes the saved copy. Alternatively, set an environment variable before launching OpenFill. Only environment variables are supported for keys outside Windows. A saved key takes priority.
3. Turn on **Cloud services**. Begin with **Generate → Automatic**, one variation and the default random seed. An enabled advisor or generator may receive your prompt. Generate does not upload your open picture, even when the result goes into a selection.
4. For edits, large removals or extending an empty canvas, separately enable **Allow sending the image and mask**. The selected image provider may receive the full visible picture, including areas outside the selection. Use only artwork you can send to that provider. To outpaint, enlarge the canvas, select the empty edge and run Automatic Edit with “outpaint” or a description of the extension.

| Provider | Environment variable | Role in Automatic |
| --- | --- | --- |
| [fal.ai](https://fal.ai/models/fal-ai/flux-pro/v1/fill/api) | `FAL_KEY` | Generation, masked replacement, removal and outpainting |
| [OpenRouter](https://openrouter.ai/docs/guides/overview/multimodal/image-generation) | `OPENROUTER_API_KEY` | Text advice and image generation |
| [OpenAI](https://developers.openai.com/api/docs/guides/image-generation) | `OPENAI_API_KEY` | Generation, detailed masked edits, removal and outpainting |
| [Anthropic](https://platform.claude.com/docs/en/api/messages/create) | `ANTHROPIC_API_KEY` | Text advice for choosing among available methods |
| [Magnific](https://docs.magnific.com/api-reference/image-expand/post-flux-pro) | `MAGNIFIC_API_KEY` | Realistic generation and rectangular canvas expansion |

An eligible job may make **one paid routing request and one paid image request**. Anthropic takes priority over OpenRouter for advice when both are checked. The text advisor sees route descriptions and up to 4,000 characters of the request. It can select only an available route. You can leave both advisors unchecked and use the built-in rules with the other image providers. Enabling a service does not guarantee it will be chosen.

Select, manually chosen models, reference edits, fixed seeds, multiple requested variations, negative prompts and custom strengths continue to use existing engines. Automatic keeps small removals and recognized local color and sign-text work on those engines. A cloud result supplies one image. When a cloud request fails, OpenFill falls back to the existing Automatic path without trying another paid provider. Cancelling stops OpenFill from applying a pending image. A request already submitted may still incur a charge.

Cloud routing is experimental. The ranking rules are provisional until cloud results have been rated. Turning the master switch off restores the existing Automatic choices without deleting saved keys.

## Generate a picture

Choose **Generate** and describe your picture. On supported ComfyUI models, add and reorder reference images. Generate keeps its own reference list separate from Edit. Automatic takes the number of references into account when choosing a compatible model.

- Choose **New image** to create a separate document, even if you have another picture open. Choose an aspect ratio and enter the target megapixels.
- Choose **Layer** to place the picture on the current canvas. With a selection, OpenFill fits the picture to the selection and uses its soft edges as a layer mask.

Request up to five variations. The first layer is visible when they arrive. In a new Generate document, click its **Recent** thumbnails to switch pictures. Shift-click to recall the prompt. If the document changes, the shortcuts return to prompt recall. You can also use PhotoCraft’s Layers panel.

Generate lists the models that can start from a description. On an existing ComfyUI server these are FLUX 3 Image Klein, Qwen Image 2.1 (full and Lightning), MiniMax H3 Image, FIBO 2.0, [MOSS Image](#moss-image) and [Ideogram 4.6 Dev](#ideogram-46-dev), as far as the server has them, and any 4-channel [SDXL](#sdxl) checkpoint a custom build has registered (the public registry starts empty). On the managed engine they are the installed SD 1.5 and SDXL models that Create uses. Generate runs on the shared server, or with [Multi-engine](#use-a-different-engine-for-each-mode) on the server chosen for Generate, and starts on FLUX 3 Image Klein where the server has it. The panel remembers the model you pick, apart from Edit's; the browser view keeps it until the page is reloaded.

A server's model draws at the size it was made for, in the layer's proportions: about 1 megapixel for FIBO, MOSS Image and a registered SDXL checkpoint, 1 to 1.8 for Qwen, 1 to 4 for FLUX 3 and Ideogram, and always about 4 for H3. A layer of such a size is drawn as it is; any other is fitted to the layer afterwards, so a very large canvas gets a softer picture.

**Automatic** is an optional Generate choice on engines with plain Ideogram 4.6 Dev and another ordinary generator. Put each piece of required text in its own quotes. Automatic favours FLUX 3 Image Klein for general pictures, many short inscriptions and photos of several simply labelled objects. It favours Ideogram for longer copy, complex lettering, multiple lines and designed layouts. It chooses one visible model and leaves Magic Prompt off. Check the [Ideogram terms](#ideogram-46-dev) before using it. Pick a named model to guarantee a particular generator.

## Select an object

Open **Filter → Plug-ins → OpenFill**, then choose **Select**. Click inside an object in the panel preview, or drag a tight box around a small or overlapping object. Release to select its outline. Escape cancels the drag. After refining the outline in PhotoCraft, choose **Show selection overlay** to see the current mask in blue on the thumbnail. You can also enter **the teaspoon beside the cup** and press **Select by description**. A description can narrow a click or a box to the part you want.

Use **Add** to include another object or **Subtract** to take one out. To expand the selection, move the **Grow selection** slider or type **1–500** in the pixel field beside **Grow**. Click **Grow** or press **Enter** in the field. Each press expands the outline by that many document pixels and gives you one Undo step. Both panels remember the last amount you applied, starting at 4 px. Grow also works with a PhotoCraft lasso or marquee, even without ComfyUI. Switch straight to **Edit** or **Remove** to use the selection.

With **With its attached parts** ticked (it is by default), a selection also takes what is attached to the object or held by it: a bin's wheel, a skier's skis, an umbrella in a hand, a kite's string, a dog's leash. Untick it to pick one part on its own. Very fine lines the model cannot follow, such as the painted rigging of a small sailboat, can still be left out; add those by hand. A click that finds no object looks closer around the click and then asks the model what is there before it gives up, and a click a pixel off a thin object (a string, a pen, a cable) still picks it.

The preview is read from PhotoCraft while you are at the OpenFill panel (the pointer over it, or typing in it) and after a click on **Show selection overlay**. While you work in PhotoCraft the last preview stays, and for a document not shown yet a line asks you to move the pointer to the panel. A layered document is read through a merged copy, which is in front in PhotoCraft for a moment and then closed; this is why deleting or moving layers with Select open no longer brings up PhotoCraft's "Saved ... with 1 warning" notices. On Linux in a Wayland session the pointer cannot be followed once it leaves the panel, so there the preview is read while the panel has the keyboard, and the line asks for a click in the panel instead.

**AI setup:** use a ComfyUI build with the built-in [WeVisOne-VL Detect node](https://github.com/Comfy-Org/ComfyUI/pull/17632). Put one of the [Comfy-Org WeVisOne-VL encoders](https://huggingface.co/Comfy-Org/WeVisOne-VL/tree/135355350443103e34089dd39264fe0651691929/text_encoders) in that server's `models/text_encoders` folder. Use the ComfyUI conversion, which includes the mask decoder. The 4B BF16 file is 9.7 GB; 2B and INT8 files are also supported. OpenFill discovers the file by its loader name. These weights are optional and are not part of the OpenFill download.

For clearly separated objects in a row or column, try “the second chair from the left”, “the first and third chairs from the right”, “the middle two chairs” or “all chairs except the leftmost one”. Select can reuse the matches as you refine the request. When it cannot tell the order, it sends the original description to the model. Check the selection overlay if objects overlap or one is missing.

A short description of a garment on its own, a specified group like “the two leftmost chairs”, or quoted wording like “the word ‘OPEN’” limits the attached-parts search. This helps keep the wearer, a third object, or adjacent lettering out of the selection.

## Find or add a ComfyUI server

Open **Engine → Find servers** to check this computer and the nearby IPv4 LAN for running ComfyUI servers on ports 8188 and 8000. The finder also checks each saved address on its configured port. Choose **Add** beside a result, give it a name, and click **Save server**. Choose it from **Shared engine**, or use **Multi-engine** to assign it to one mode. The native and browser panels share the saved list.

**Engine → Add server** also accepts a hostname and port, a full HTTP(S) address, or an existing SSH alias such as `ssh://studio:8188`. For SSH, use an alias that already connects with your key and whose host key you trust. The port in the address is the ComfyUI port on that computer. An offline server can be saved and checked when it comes online. On a managed installation, choosing **Managed ComfyUI** returns to the previous local setup.

## Use a different engine for each mode

By default every mode shares the configured engine. Open **Engine**, check **Multi-engine**, and choose a ComfyUI server for each of **Generate**, **Select**, **Edit** and **Remove**. Generate lists the models of the server chosen for it. Assignments saved before Generate had its own picker keep it on Edit's server until you change it; Create, in Edit, follows Edit. Choose **Other ComfyUI URL…** to enter another server address or a local forwarded port. Two modes can share a server. Assignments save immediately and are remembered when you turn Multi-engine back on. **Check** tests the engine for the current mode.

Start the selected ComfyUI servers and install each model on the server assigned to its mode. After the first use, switching tabs leaves the servers running so ComfyUI can reuse loaded models as its GPU memory permits. Separate GPUs give each mode its own memory. Grow and Local removal run inside PhotoCraft.

An existing `selection-engine.json` adds **Local WeVisOne** to the Select picker. It specifies `port`, absolute paths to `python`, `comfy_dir` (contains `main.py`) and `data_dir` (contains `models`), and an optional `cuda_device` index. Choosing this helper in Multi-engine starts it on demand. When Multi-engine is off, Select uses the shared server even if this file exists.

## Edit with an existing ComfyUI

1. Start ComfyUI on the computer with the [compatible model files](#existing-server-models).
2. Open **Engine** in PhotoCraft with OpenFill and select your server under **Shared engine**. If it is missing, use **Find servers** or **Add server**. Click **Check** in Edit.
3. Select the area to edit and choose a model in **Edit**. Use **Select All** to edit the whole image. If a model is missing, check its files and nodes on that server and its visibility in **Manage Models**.

### Automatic Edit

**Automatic** in Edit's Model menu picks complementary methods and labels each result. For an appearance change it usually starts with Qwen. For a new or replacement object it usually starts with FIBO Turbo. Whole-picture edits use Qwen and H3. When FIBO is available you can compare Preserve and Replace, or two replacement seeds for a new object in a box. Automatic appears when at least two of the three model families are available. You can always select a model yourself.

For an object swap with the default settings, a preview may appear before the other options finish. Automatic can put Qwen first for a large subject, a weak replacement, a repair that spills beyond your selection or one with excessive detail. You can still compare all the results.

Automatic runs with the settings its edits were rated with (Auto-feather, FIBO's boundary match and context), whatever is saved in the panel, and saves nothing. It also gives the edit room: a tight object selection is grown so that Auto-feather's soft band lies outside the object, and a different object (a scooter for a bicycle) gets the hull of the old one's outline, a little enlarged. Pick a model yourself to use reference images or one model only. Keep and Discard add one line to `edit-choices.jsonl` in the profile with the models offered and the one kept; no pixels or prompts are stored.

For lettering, select the letters and try **Change the word COFFEE to MATCHA**. If the mask traces a single line of contrasting letters, Automatic can include the spaces inside that line. For mixed case or several words, quote both strings, as in **Replace the text “Day One” with “Day Two”**. For precise control, select the desired area and choose a specific model.

Some edits offer an additional **Local color** or **Local text** result. These run on the CPU when the original pixels and the instruction are suitable. Local text uses available system fonts for simple block capitals. Check letter shapes, old ink and edge colour before keeping a result. The normal model results remain available. A completed thumbnail can appear in the existing progress area while the other versions render. The first preview can differ from the final first choice.

### Outpaint a grown canvas

Grow the canvas in PhotoCraft (Crop past the picture's edge, or Canvas Size), select the new empty area along a side with the marquee, and run **Edit** with Automatic, or with FIBO Edit or FLUX 3 Klein picked yourself. An edit of empty canvas is an outpaint: the picture is carried on into the area, as many results as **Variations** says, drawn at the picture's own resolution with no line along the old edge. A long band is painted in parts, and bands on several sides can be selected together. It works whether the new area is the background colour (a document with a Background layer) or empty.

FIBO's results alternate between two views of the picture, and each label starts with its view. **Wide** has more of the picture in view, so it stays closer to its style and layout; it is drawn as a draft and then redrawn at full resolution, and it may show something from the picture a second time. **Close** sees only what is beside the new area. Two variations give one of each; on a picture of about a megapixel the two views are the same, so each result is drawn once. Type what the new area should show to steer it ("more beach and dunes"); "outpaint" alone works too. A band deeper than about 1400 px comes out softer, and the panel says by how much: grow the canvas in steps.

An area counts as empty canvas by what its pixels show: one flat colour, or nothing, along at least half of a side and out to the canvas's edge. A picture's own perfectly flat margin is treated the same; pick another model (Qwen, H3) to edit such an area as before. A corner is painted with the side beside it.

### Remove an object

1. Lasso the whole object and a narrow margin of background. Leave some unselected background for OpenFill to sample. With **With its shadow and reflection** ticked (it is by default), the object's own shadow and reflection are found and removed with it; otherwise include them in the selection.
2. Open **Remove** and choose **Automatic** under **Kind of removal**. When the models are available, the usual two repairs for a selection under 1% of the picture come from RORem and LaMa. Without LaMa, Automatic can use two RORem variations. For larger selections the usual pair is FLUX 3 and RORem, with [Ideogram 4.6 Dev](#ideogram-46-dev) as a third when available. A broad subject can put Ideogram first. A thin object crossing a quiet background can put RORem first. The engine skips a repair that kept the grey guide and tries other methods if an object remains. If only some models are available, **Kind of removal** explains the choices. When none of the usual methods is available, Automatic can use H3 or choose a method based on the surrounding picture.

   For large objects on a graded backdrop, stripes or a repeating print, Automatic can show a Local preview early. It checks the proposed repair against the visible background and needs enough exposed pattern to confirm a repeat. The model alternatives still run. Leave **With its shadow and reflection** on to catch a dark contact shadow under the object. Turn it off if a neighbouring detail needs to stay outside the repair.
3. Choose **Variations** (1–5), press **Remove**, then click each result thumbnail to compare it on the canvas. You can also run another method on the same selection to add alternatives.
4. Choose **Keep** under the result you want, or **Discard** to return to the original.

**With its shadow and reflection** asks the selection model for the selected object's own shadow and its reflection, checks each find against the picture, and removes them with the object; the panel says when it took one along. On plain surroundings it also takes the object's own edge and contact shadow just outside the selection, which every method would otherwise leave as a dark line. A shadow that does not touch the object, and a reflection in a mirror beside it, are not found; select those yourself, or untick the box to remove only what you selected. When the engine is not running, the look-up starts it only if the removal needs it anyway, and if the engine is busy the removal goes ahead and the panel says the shadow was not looked for. Like Automatic Edit, Automatic Remove runs with the settings its repairs were rated with. Where the surroundings are plain (a studio backdrop, a wall, a clear sky), it also shows Local's repair as a third choice, because the other methods tend to leave a ghost or a blob there.

Remove adds a small, softly blended margin around the selection to clear outlines. The original selection stays available. Local tries different ways to continue the surrounding light or texture. On a patterned backdrop with similar colors around the lasso, Local limits its texture samples to matching background patches. This helps keep a nearby person or other object out of the repair. If several attempts produce identical visible pixels, the panel shows one copy and tells you how many distinct repairs it found.

| Situation | Method to try | What the comparison showed |
| --- | --- | --- |
| Smooth studio backdrop | Local background repair | Continued the lighting behind a character and a bottle. Works offline. |
| Wires, paving or small clutter | LaMa (Big-LaMa) | Removed a cable across a launch pad and continued paving joints. |
| Reflective object on overlapping surfaces | RORem (SDXL removal) or LaMa | Both removed a spoon from a cup and saucer. |
| Missing recognizable shape | Qwen Image 2.1 Lightning | Reconstructed a plausible wheel and a cat's eye. Other scenes retained the object or showed artifacts. |
| Water and surface bubbles | Rebuild background (FIBO Dev) | Continued bubbles behind a diver. Inspect for invented details or a visible boundary. |
| Covered lettering | Original artwork or retyping | All tested models changed or lost letters beneath an opaque label. |

Automatic advice samples the rectangular extent of a lasso and the nearby background. The removal itself uses the full selection mask. The samples describe visible lighting and texture. For a recognizable hidden feature or lettering, the situation menu lets you supply that context.

**Existing ComfyUI servers.** The chooser checks the selected server. For Big-LaMa, install [ComfyUI-RMBG](https://github.com/1038lab/ComfyUI-RMBG) there. Its LaMa Remover uses `models/RMBG/Lama/big-lama.pt` and can download the roughly 206 MB checkpoint on first use. LaMa keeps the normal repair first. For additional choices, it processes the same image and mask from different orientations and aligns each result back to the canvas. For [RORem](https://huggingface.co/LetsThink/RORem/tree/22d02de974c8dc92c717cd3431f8b0fe0eeecc3b), use these loader names. Subfolders are supported.

| Downloaded file | ComfyUI model path |
| --- | --- |
| `unet/diffusion_pytorch_model.safetensors` | `models/diffusion_models/RORem-unet.safetensors` |
| `text_encoder_2/model.safetensors` | `models/text_encoders/RORem-clip-g.safetensors` |
| `vae/diffusion_pytorch_model.safetensors` | `models/vae/RORem-sdxl-vae.safetensors` |
| Standard [CLIP-L](https://huggingface.co/comfyanonymous/flux_text_encoders/blob/main/clip_l.safetensors) | `models/text_encoders/clip_l.safetensors` |

Qwen removal uses the four-step Lightning model described above with the original image and a guide: a second copy with the selected place filled from its surroundings and outlined in red just outside the selection. The outline never reaches the result. With the object only tinted red in the guide, Qwen often left it in place. FIBO removal uses Dev with its original encoder and a locally repaired guide. If its reconstruction differs sharply from that guide, OpenFill returns the local repair and identifies the fallback in the job notice. **Manage Models** controls visibility. The managed engine retains its existing removal choices.

### Connect to ComfyUI on your LAN

For a server that already accepts LAN connections, enter its address in **Engine → Add server**. For a server bound to its own loopback interface, enter an existing SSH alias such as `ssh://studio:8188`. OpenFill opens the local forward when you connect. Each saved SSH server gets its own local port.

If you already maintain an SSH tunnel yourself, save its local HTTP address in **Add server**. The ComfyUI server you choose processes the image, mask, prompt and references for the job. [OpenSSH port forwarding](https://man.openbsd.org/ssh#L) · [ComfyUI server routes](https://docs.comfy.org/development/comfyui-server/comms_routes)

## Existing-server models

Edit discovers the supported MiniMax H3 Image, MOSS AnyPaint, FLUX 3 Image Klein, Qwen and FIBO checkpoints when their companion weights and nodes are available. [Generate](#generate-a-picture) offers those of them that can start from a description (all but MOSS AnyPaint and SDXL inpainting checkpoints), and [MOSS Image](#moss-image) and [Ideogram 4.6 Dev](#ideogram-46-dev). Use the [managed model catalog](#managed-engine-models) for the original Fill, Remove, Expand, and Create tools.

### MiniMax H3 Image

On an existing ComfyUI server with the native `MiniMaxH3ImageConditioning` node, use `minimax_h3_image_pruned_int8_convrot.safetensors`, `minimax_h3_image_vae_fp16.safetensors`, and either `qwen3vl_32b_minimax_h3_int8_convrot.safetensors` or `qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors`. INT8 is preferred when both encoders are visible; NVFP4 requires compatible hardware. The model appears in both Edit and Remove. It uses six steps, processes a crop near 4 megapixels, and protects the area outside the selection. For Remove, **Automatic** selects H3 when it is available and visible on the current engine. The **Method** field shows which model will run. OpenFill clears the selected object using nearby background, then H3 refines that area. Remove uses the selection’s feather and a small outward blend to match the surrounding surface. The completed job shows the model and server used. This discovery applies to existing servers; managed-engine installation does not install these files. [Model files](https://huggingface.co/Comfy-Org/MiniMax-H3-Image)

### MOSS AnyPaint

MOSS AnyPaint repaints the selection with MOSS-Image Base and the community AnyPaint adapter. Write a description of the finished picture, not an instruction: for example, “a green metal sign with a white arrow on a brick wall” rather than “make the sign green.” It uses eight Euler steps at CFG 1, samples a crop of about one megapixel, and protects the area outside the selection. It does not accept reference attachments. It is also a manual **Method** in Remove: OpenFill writes its own empty-background description, and the model never sees the removed object, so it cannot copy it back. On frozen test scenes it removed every object without inventing a new one, but LaMa and Qwen Lightning matched the clean backgrounds more closely, especially on fine gravel and grass. **Automatic** keeps choosing H3. Because it repaints the whole selection instead of adjusting what is there, select a little background around the object and keep **Auto-feather** small; a wide inward feather lets the original show through near the selection edge.

Install the [moss-anypaint](https://github.com/alexw5702-afk/moss-anypaint) node pack (v0.2.0, MIT) on a ComfyUI build with native MOSS-Image support (v0.43.0 or later), then add these files. The AnyPaint adapter is an unofficial community release, not endorsed by the MOSS-Image authors.

| Folder | File | Source |
| --- | --- | --- |
| `models/diffusion_models` | `moss_image_base_int8_convrot.safetensors` or `moss_image_base_bf16.safetensors` | [Comfy-Org MOSS-Image](https://huggingface.co/Comfy-Org/MOSS-Image) (Apache-2.0) |
| `models/text_encoders` | `qwen3.5_9b_int8_convrot.safetensors` or `qwen3.5_9b_bf16.safetensors` | Comfy-Org MOSS-Image |
| `models/vae` | `flux2-vae_small.safetensors` | Comfy-Org MOSS-Image |
| `models/loras` | `moss_anypaint_rank32.safetensors` | [yijunwang2/moss-anypaint](https://huggingface.co/yijunwang2/moss-anypaint) (Apache-2.0) |
| `models/loras` | `lora_dmd2.safetensors` | [lodestones/MOSS-Image-Base-8-steps-dmd](https://huggingface.co/lodestones/MOSS-Image-Base-8-steps-dmd) (Apache-2.0) |

INT8 files are preferred when both precisions are visible. Use the Base model, not SFT, and the DMD2 adapter, not the older `lora.safetensors` in the same repository. KroMOSS installs that already have `kromoss_8-step_dmd2.safetensors` can use it: it is the same file as `lora_dmd2.safetensors`.

### MOSS Image

MOSS Image makes a picture from a description in [Generate](#generate-a-picture). It does not edit or remove. It runs on its own, without the AnyPaint adapter: 25 steps at CFG 2.5 with the `er_sde` sampler and skip-layer guidance, at about one megapixel. It needs a ComfyUI build with native MOSS-Image support and the `SkipLayerGuidanceDiTSimple` node, and three of the files above: a text encoder, `flux2-vae_small.safetensors` and a diffusion model. `moss_image_sft_int8_convrot.safetensors` or `moss_image_sft_bf16.safetensors` is used when the server has it, otherwise the Base file. It needs neither the moss-anypaint node pack nor the two adapters. [Model files](https://huggingface.co/Comfy-Org/MOSS-Image)

### Ideogram 4.6 Dev

Ideogram 4.6 Dev makes a picture from a description in [Generate](#generate-a-picture) and is a method in [Remove](#remove-an-object). It does not edit a selection. It is the model to pick for lettering, logos, posters and layouts: it prints the words you put in quotation marks and keeps to hex colours you name. It draws in 12 steps at 1 to 4 megapixels and takes no negative prompt.

It is listed once for each version the server has. **INT8** is the smaller one (9.6 GB, for cards from 24 GB); **BF16** is the full-precision model (18.6 GB, for cards with 48 GB or more). In tests the two drew the same picture from the same description, BF16 with slightly cleaner fine detail (a hand). On one test server INT8 took about half the time (about 3 s against 6 s for a megapixel, 14 s against 30 s for 4 megapixels); on another the two took the same time. Each version is listed again as **Magic prompt** where the server has that LoRA: the text encoder first rewrites your description into the long caption the model was trained on. That gives fuller layouts from a short description, takes about 15 s longer on a fast card and over a minute on a slow one, and adds things you did not ask for (a tagline, a date, an extra object), so use the plain entry when the wording must be exact. With the plain entry, name the background of a flat design, or it may come with a painted transparency checkerboard.

In Remove, the plain entries are a **Method**, and **Automatic** adds Ideogram's repair once a selection covers 1% of the picture, beside its other two, so you choose among three there. The model is shown the selection as flat grey and asked for the background. A blind panel of AI raters rated 129 of its removals: together with FLUX 3's and RORem's repairs it gave a good one on more pictures than those two alone (15 of 27 pictures that were kept back for the test, against 8). It rebuilds railings, grass and court lines that other methods smear. It can also put a new object where the old one stood, and it is weaker on 3D renders, on selections over a fifth of the picture and on thin parts under 1%, where Automatic does not use it. Now and then it keeps the grey instead of painting background (4 of the 129): Automatic drops such a repair, says so, and goes on to the next method. Removal runs at up to 4 megapixels, and Automatic uses the INT8 version where a server has both, because full precision made the same pictures in one and a half times the time or more. The Magic prompt entries are offered in Generate only.

It needs ComfyUI 0.48.0 or newer: an older one is not offered the model, because it would load the file as Ideogram 4. Accept the licence on the [model page](https://huggingface.co/ideogram-ai/Ideogram-4.6-dev-Comfy) to get the files; each may sit in a subfolder of its model folder.

| ComfyUI model path |
| --- |
| `models/diffusion_models/ideogram_4.6_int8_convrot.safetensors` or `ideogram_4.6_bf16.safetensors` |
| `models/text_encoders/qwen3vl_8b_int8_convrot.safetensors` or `qwen3vl_8b_bf16.safetensors` |
| `models/vae/flux2-vae.safetensors` |
| `models/loras/qwen3vl_8b_ideogram_4.6_magic_prompt_lora_bf16.safetensors` (for Magic prompt) |

Each version runs with the text encoder of its own precision where the server has both; otherwise the one it has serves both. The licence is named Ideogram 4.6 Non-Commercial; it allows commercial use only for businesses under US$1M annual revenue.

### FLUX 3 Image Klein

FLUX 3 Image Klein edits the selection in 16 steps. The selection is greyed in the picture the model sees, and the area outside it is protected. Write an instruction, such as “change the sign to bright green.” It works at about 4 megapixels and does not accept reference attachments. In blind ratings its edits scored lower than Qwen and FIBO (2.1 of 5 stars; it often changed too much).

It is also a **Method** in Remove, where it is the best-rated method on selections covering 1% of the picture or more (3.9 stars on 46 pictures, against 3.2 for RORem). Removal keeps the original surroundings fixed while the model fills the selection, so the repair matches them. It takes about 35 s on a recent NVIDIA GPU, or about a minute on large selections. **Automatic** shows its repair first once a selection covers 1% of the picture, with RORem beside it.

It needs a ComfyUI build with native FLUX 3 Klein support (the `ReferenceMultiLatent` node and the `flux3` text-encoder type) and an NVIDIA GPU that runs NVFP4 models. Accept the license on the [model page](https://huggingface.co/black-forest-labs/flux-3-image-klein-comfy), then put the three files in a `FLUX-3-Image-Klein` subfolder of each model folder. OpenFill only offers the model when all three are found at these paths.

| ComfyUI model path |
| --- |
| `models/diffusion_models/FLUX-3-Image-Klein/flux3-image-klein-nvfp4.safetensors` |
| `models/text_encoders/FLUX-3-Image-Klein/qwen3vl_4b_bf16.safetensors` |
| `models/vae/FLUX-3-Image-Klein/flux2-vae.safetensors` |

Its FLUX Kommunity License limits commercial use of the output to companies under US$5M annual revenue.

### Qwen Image 2.1

Qwen 2.1 uses `qwen3vl_8b_fp8_scaled.safetensors` in `models/text_encoders` and `qwen_image_2.1_vae_bf16.safetensors` in `models/vae`. Put one or both diffusion checkpoints in `models/diffusion_models`.

| Model | Diffusion filename | Sampler |
| --- | --- | --- |
| Qwen Image 2.1 | `qwen_image_2.1_bf16.safetensors` | 25 Euler steps at CFG 1 |
| Qwen Image 2.1 Lightning v2 RL | `qwen_image_2.1_lightning_v2_rl_bf16.safetensors` | Four Euler steps using the published sigma schedule |

The Qwen Image 2.1 release provides the full BF16 model and VAE. The encoder comes from the Comfy-Org Qwen3-VL release. ComfyUI needs the native `TextEncodeQwenImage21` and `QwenImage21Cache` nodes. [Model files](https://huggingface.co/Comfy-Org/Qwen-Image-2.1) · [Encoder files](https://huggingface.co/Comfy-Org/Qwen3-VL) · [ComfyUI guide](https://docs.comfy.org/tutorials/image/qwen/qwen-image-2-1)

For Lightning v2 RL, download the pinned full FP32 transformer and convert it with the optional conversion script from the source repository. Run the script with a Python environment that has NumPy, such as the ComfyUI virtual environment. [LightX2V model and license](https://huggingface.co/lightx2v/Qwen-Image-2.1-Lightning-v2-RL/tree/682b2529ffb5ae9ba39ceb81a31ce99e602da2ee) · [Conversion script](https://github.com/Omegadarling/OpenFill-s-Baby/blob/main/tools/convert_qwen21_lightning.py)

```text
python tools/convert_qwen21_lightning.py diffusion_pytorch_model.safetensors qwen_image_2.1_lightning_v2_rl_bf16.safetensors
```

Both Qwen variants return a masked layer and preserve pixels outside the selection. Leave room in the selection for inserted objects and their shadows. A tight selection can clip the generated object.

### FIBO 2.0

Use a ComfyUI build that exposes `TextEncodeFibo2` and supports the `fibo2` CLIP loader and NVFP4 checkpoints. Put `qwen3vl_4b_bf16.safetensors` in `models/text_encoders` and `flux2-vae.safetensors` in `models/vae`. Put `fibo2_edit_turbo_nvfp4.safetensors`, `fibo2_dev_nvfp4.safetensors`, or both in `models/diffusion_models`. The optional `qwen3_vl_4b_nvfp4_full.safetensors` encoder adds Heretic choices alongside Original in the model dropdown. [Encoder and VAE](https://huggingface.co/Comfy-Org/Fibo-2.0) · [Edit Turbo checkpoint](https://huggingface.co/BennyDaBall/Fibo-2.0-edit-turbo-NVFP4) · [Dev checkpoint](https://huggingface.co/BennyDaBall/Fibo-2.0-dev-NVFP4)

In **Generation**, choose **Surrounding area** to give FIBO an adjustable crop around the selection, or **Full image** when the rest of the scene matters to the edit. The selection controls where PhotoCraft displays the generated layer in either case. Use **Preserve structure** to retain more of the original form, or **Replace selected content** for a larger change. Optional boundary color matching adjusts colors near the selection edge to help the edit blend in.

### SDXL

For SDXL out of the box, use the [managed engine](#managed-engine-models). Edit on an existing ComfyUI also supports verified full SDXL checkpoints with 4-channel base or 9-channel inpainting architectures. The public build’s registry starts empty. To add a checkpoint in a custom build, audit the SafeTensors header, verify the sampling workflow, and register the exact ComfyUI loader path and source ID. For the public loopback connection, including a LAN tunnel, the source ID is `local`. SDXL uses prompt and selection editing. Reference attachments are available with Qwen 2.1 and FIBO 2.0. [Registry](https://github.com/Omegadarling/OpenFill-s-Baby/blob/main/gimp-openfill/openfill/verified_sdxl.json) · [Registry format and validation](https://github.com/Omegadarling/OpenFill-s-Baby/blob/main/gimp-openfill/openfill/remote_sdxl.py)

### Reference images and panel layout

**Generate with references.** Choose **Reference → + Add image** in Canvas, or open **Reference Images** in the browser panel. Attach PNG, JPEG or WebP files in prompt order. The first attachment is image 1. Qwen uses `<image1>`, FIBO uses `<image_1>` and MiniMax H3 uses `<Picture 1>`. With FLUX and Ideogram, describe the images in order. The open document still determines placement for a new layer. Its pixels are never attached automatically.

OpenFill accepts up to 15 images with Qwen Image 2.1 or FIBO 2.0, five with MiniMax H3 Image, and four with FLUX 3 Klein or Ideogram 4.6 when the selected engine has the necessary nodes. The list is session-only and separate from Edit. Automatic checks that one visible model can take the full list. Attachments go to the selected ComfyUI server. Cloud providers are skipped for these requests.

**Choose where a model appears.** In **Manage models**, leave a model on **Global** to show or hide it everywhere it works. Switch to **Per mode** and check only the tools that should offer it. For a Generate-only model, leave just **Generate** checked. Automatic follows these choices. Expand shares Edit visibility. Select uses its own engine and has no model picker. Switching back to Global shows the model if any mode was checked. Existing global choices are preserved until you change them.

For **Edit**, choose a reference-capable model and use **Reference Images** to attach up to 15 PNG, JPEG, or WebP files (four for MiniMax H3 Image). Drop files onto the reference drop area in the Windows panel or browser view, or click **Add reference images** to choose them. The target document is image 1. In a Qwen prompt, use `<image2>`, `<image3>`, and so on for the attachments. FIBO uses `<image_2>`, `<image_3>`, and so on. MiniMax H3 Image uses `<Picture 1>` for the target and `<Picture 2>`, `<Picture 3>`, and so on for attachments. The reference list shows the current labels and supports reordering and removal. Attachments are kept for the current companion session.

Open **Settings → Manage models** to control global and per-mode model visibility. Drag the Canvas toolbars to move them or choose **Settings → Toolbar placement** to reset them.

Open **Settings → Generation** and click **Save settings** to change the defaults for future jobs.

**Auto-feather selection** in **Generation** softens the layer mask inward, so the transition blends into the original along the selection edge. Adjust **Auto-feather area (%)** to control the amount. Pixels outside the selection stay untouched.

[Archived browser example of a Qwen Lightning edit](https://github.com/Omegadarling/OpenFill-s-Baby/blob/photocraft-v0.43.1/docs/screenshots/photocraft-edit-0.20.3.png) · [Demo inputs from LightX2V](https://huggingface.co/lightx2v/Qwen-Image-2.1-Lightning-v2-RL#multi-reference-generation-1)

## What you need

- **PhotoCraft** from its [releases page](https://github.com/storytold/photocraft/releases). The upstream companion documented compatibility with PhotoCraft 0.12 to 0.16.
- **Windows 10 or 11, Linux, or macOS on Apple Silicon.**
- **A GPU supported by ComfyUI**. 8 GB is enough for many standard SDXL and FLUX workflows. LaMa (Remove) and SD 1.5 can use less. The Qwen 2.1 and FIBO weights have higher memory and disk requirements. [AMD graphics cards](https://github.com/beckettharriman/openfill/blob/main/docs/install.md#amd-graphics-cards)
- **ComfyUI.** On Windows the OpenFill panel downloads it for you the first time (a 1.9 GB download, 6.7 GB unpacked; the version for AMD cards is 1.6 GB). If you use OpenFill for GIMP, the same ComfyUI is found by itself.
- **Python 3.10 or newer with Pillow.** You can use ComfyUI's existing Python on Windows, macOS or Linux without installing another one. Tk is optional: with it, you get a separate OpenFill panel; without it, you get a tab in your default browser.
- **Disk space** for the models. LaMa is about 0.2 GB. The largest checkpoints and their encoders can need tens of gigabytes.

## Install on Windows

1. Install PhotoCraft (the `.msi`).
2. If you already have ComfyUI, you can use its Python without installing another one; see [using ComfyUI's Python](#use-comfyuis-python). Otherwise, install Python from [python.org](https://www.python.org/downloads/windows/).
3. Unzip the [fork installer](https://github.com/Omegadarling/OpenFill-s-Baby/releases/latest) and double-click **Install OpenFill for PhotoCraft.cmd**. It adds **PhotoCraft with OpenFill** to the Start menu and the desktop.
4. Open **PhotoCraft with OpenFill**. The Canvas controls appear over PhotoCraft.
5. For the managed engine, open **Settings → Computer → Local setup**.
   - **AI engine not found**: press **Download ComfyUI**. It downloads and unpacks in the background (a few minutes) into `%LOCALAPPDATA%\OpenFill\ComfyUI`. With an AMD card it gets ComfyUI's version for AMD cards. If you already have ComfyUI, press **Browse** and pick the folder that has `main.py` in it (or the portable folder).
   - **No models installed**: open **Settings → Manage models**. LaMa (removing things, 0.2 GB) and DreamShaper 8 Inpainting (fill, expand and create, 2 GB) cover every tool.

If the selected Python has no Tk, the OpenFill panel opens in a tab in your default browser. PhotoCraft stays in its own window. No browser is installed or chosen for you. See [using ComfyUI's Python](#use-comfyuis-python).

To remove it, run `Install OpenFill for PhotoCraft.cmd --uninstall` from a command prompt in the unzipped folder. PhotoCraft stays installed, and your settings and models stay where they are.


## Use ComfyUI's Python

You do not need a second Python installation. OpenFill can run in ComfyUI's Python environment on Windows, macOS and Linux. It needs Python 3.10 or newer and Pillow, which ComfyUI normally already has. Selecting this interpreter does not change ComfyUI's packages.

Open a terminal in the unzipped OpenFill folder. Set the path to the Python you already use for ComfyUI, then run the installer.

Windows portable ComfyUI, in **Command Prompt**:

```bat
set "OPENFILL_PYTHON=C:\ComfyUI_windows_portable\python_embeded\python.exe"
"Install OpenFill for PhotoCraft.cmd"
```

macOS or Linux, for example:

```sh
OPENFILL_PYTHON="$HOME/ComfyUI/.venv/bin/python" sh install.sh
```

Change the example path to match your installation. A virtual environment may be named `venv` instead of `.venv`; Windows virtual environments use `Scripts\python.exe`. Paths with spaces work. The launcher remembers the chosen Python. If you move or remove that environment, rerun the installer with its new path.

With Tk available, OpenFill shows the movable Canvas controls. Without Tk, it opens the browser interface in a normal tab in your default browser on all three platforms. The page runs locally. Keep PhotoCraft open while using it. To try this without installing launchers on macOS or Linux, set the same variable and run `sh openfill-photocraft.sh`.

### After updating PhotoCraft

The launcher looks for PhotoCraft each time it starts, rather than storing a version number. An update in the usual installed location should be found automatically. OpenFill keeps its ComfyUI folder setting and models separate from the PhotoCraft installation. Explicit `--photocraft` or `PHOTOCRAFT_BIN` paths take priority. Portable copies, moved apps or old symlinks may still point to an older version, so keep one intended copy in the standard location or update that explicit path. A future PhotoCraft API change may still need an OpenFill update; automatic discovery is not a compatibility guarantee.

## Install on Linux

1. Unzip the [fork installer](https://github.com/Omegadarling/OpenFill-s-Baby/releases/latest) and run `sh install.sh` in the unzipped folder.
   - No PhotoCraft yet? The installer offers to download it for you (the official Linux build, SHA-256 checked, no admin rights).
2. Open PhotoCraft the usual way: from the app menu, or by opening an image in the file manager. OpenFill comes with it.
3. For the managed engine, choose your ComfyUI folder or follow ComfyUI's [manual install](https://github.com/comfyanonymous/ComfyUI#manual-install-windows-linux), then use **Open model manager** to install models. [AMD on Linux](https://github.com/beckettharriman/openfill/blob/main/docs/install.md#amd-on-linux)

The installer gives PhotoCraft's menu entry to OpenFill (a copy in `~/.local/share/applications` that starts PhotoCraft through OpenFill). If you'd rather keep them apart, run `sh install.sh --separate-icon` and use "PhotoCraft with OpenFill" instead.

To remove it: `openfill-photocraft-uninstall`. Your settings and models stay.

## Install on macOS

The upstream installer was tested with PhotoCraft 0.16.0 on an M3 MacBook Air. [Upstream test results](https://github.com/beckettharriman/openfill/tree/main/docs/evidence/macos-photocraft-2026-10-26)

1. Install PhotoCraft from its [macOS DMG](https://github.com/storytold/photocraft/releases) in `/Applications` or `~/Applications`.
2. Install Python 3.10 or newer from [python.org](https://www.python.org/downloads/macos/), which includes Tk, then run `python3 -m pip install Pillow`. You can instead use your existing ComfyUI Python with Pillow; Tk is optional. See [using ComfyUI's Python](#use-comfyuis-python).
3. Set up ComfyUI using the [Mac engine steps](https://github.com/beckettharriman/openfill/blob/main/docs/install.md#macos), or use your existing ComfyUI and models.
4. Unzip the [fork installer](https://github.com/Omegadarling/OpenFill-s-Baby/releases/latest) and run `sh install.sh` from the unzipped folder.
5. Open `~/Applications/PhotoCraft with OpenFill.app`. For the managed engine, use **Engine** to choose your ComfyUI folder and **Manage Models** to install models such as LaMa and DreamShaper 8.

The panel floats independently; following PhotoCraft when it moves or minimizes is Windows-only. To remove OpenFill, open `~/Applications/Uninstall OpenFill for PhotoCraft.app`, or run `sh install.sh --uninstall`. PhotoCraft, settings and models stay.

## Using it

Make a selection in OpenFill's Select mode or in PhotoCraft. In Edit, type the change you want and press Enter. You can also pick **Filter > Plug-ins > OpenFill** in PhotoCraft to bring the panel back.

| Mode | What it does |
|---|---|
| Generate | Makes a picture from your description and optional reference images, as a new layer in the open image (the whole canvas, or the selection with the selection as its mask) or as a new image when none is open. |
| Select | Click or describe an object, add or subtract matches, or grow the current selection. |
| Edit | Edits the selected region on an existing ComfyUI. Attach references with Qwen 2.1 or FIBO 2.0, or use a verified SDXL checkpoint for a prompt-based selection edit. |
| Edit → Fill | Fills the selection from your prompt, or from the surroundings with no prompt. Up to 5 variations. |
| Remove | Fills an object's selection from nearby texture or reconstructs the background with FIBO on an existing server. Managed mode also offers LaMa and its other installed removers. |
| Edit → Expand | Grows the canvas: drag the frame's edges, or pick a ratio (Original adds 25 % on each side; 1:1, 5:4, 4:3, 3:2 and 16:9, landscape or portrait). It paints the new edges. |
| Edit → Create | Text to Image as a new image (square, landscape or portrait), or as a layer in the open image. With a selection, the layer fills the selection. |

While it works you see a live preview. Click the result thumbnails to compare the edits in PhotoCraft. In Edit, click **Generate** again on the same document to add to the pending choices. The earlier choices stay visible while the new batch runs. Use **Keep**, **Keep all**, or **Discard** directly below the thumbnails to resolve the set.

Every generated image result is a new layer with a mask (variations go into a group), and it is **one step** in PhotoCraft's history: one Undo takes a fill or a whole expand back. Keep leaves it one step, and Discard takes it back completely. Your selection stays as it was, and the clipboard is never touched.

The panel stays with PhotoCraft and hides when PhotoCraft is minimized. The arrow at its top right folds it into a small strip. Expand **Manage Models** to manage model files, **Engine** for ComfyUI settings, or **Generation** for generation settings.

In managed mode, OpenFill starts ComfyUI in the background and stops it when PhotoCraft closes. In existing-server mode, you control the ComfyUI process.

## Managed engine models

The model manager shows what fits your graphics card. Each model has its own license; the model manager links to it. On an AMD card it marks the GGUF models (FLUX.1 Fill GGUF, Qwen Image Edit), which have been reported to give only noise on some Radeon cards.

| Model | Size | For | License |
|---|---|---|---|
| LaMa | 0.2 GB | Remove (default) | Apache-2.0 |
| MAT Places512 | 0.1 GB | Remove | **CC BY-NC 4.0, non-commercial** |
| RORem (SDXL eraser) | 6.5 GB | Remove | Apache-2.0 |
| FLUX.1 Fill object removal LoRA | 0.3 GB, on FLUX.1 Fill | Remove | MIT for the LoRA, but it runs on FLUX.1 Fill: **non-commercial** |
| DreamShaper 8 Inpainting | 2.0 GB | Fill, Expand, Create | CreativeML OpenRAIL-M |
| SD 1.5 Inpainting, Realistic Vision V6 Inpainting | 4.0 / 2.0 GB | Fill, Expand, Create | CreativeML OpenRAIL-M |
| RealVisXL V5, Juggernaut XL v9, SDXL base (with the Fooocus inpaint patch, 1.2 GB) | 6.5 GB each | Fill, Expand, Create | CreativeML OpenRAIL++-M / OpenRAIL-M |
| FLUX.1 Fill dev (GGUF Q4, GGUF Q6, full) | 10 to 27 GB | Fill, Expand | **FLUX.1 [dev] Non-Commercial License** |
| Qwen Image Edit 2511 (GGUF Q4) | 21 GB | Fill, Expand | Apache-2.0 |

The managed engine also scans your own model files. Put compatible SD 1.5 inpainting or 4-channel SDXL `.safetensors` checkpoints in `models/checkpoints`. SDXL fill uses the Fooocus inpaint patch. Put compatible FLUX.1 Fill `.safetensors` or `.gguf` weights in `models/diffusion_models` or `models/unet`. Recognized models appear as “your file.”

## Good to know

- **Use OpenFill's way to open PhotoCraft** ("PhotoCraft with OpenFill", or the menu entry the installer set up on Linux). A PhotoCraft opened another way has no control channel; OpenFill notices and asks you to close it and open it again.
- **Images opened while it runs** (double-click in the file manager) open as tabs in the same PhotoCraft, as long as they are in your home folder.
- **8-bit round trip.** Pixels travel as 8-bit PNG files, because PhotoCraft's control channel doesn't offer direct pixel access yet ([storytold/photocraft#7779](https://github.com/storytold/photocraft/issues/7779)). On 16-bit documents the generated layer is 8-bit.
- **FLUX on 8 GB is slow.** A FLUX.1 Fill fill took about 3 minutes on the RTX 4070 Laptop GPU, and the FLUX removal LoRA about 4. RealVisXL took 25 to 45 seconds, LaMa about 5.
- **Linux on Wayland:** PhotoCraft answers OpenFill only while its window is drawing. If it's minimized or fully covered when a result is ready, the panel says so and OpenFill waits until you bring it back. On Windows a minimized PhotoCraft keeps working.
- **The Filter > Plug-ins entry** needs a pixel layer to be active (PhotoCraft greys out filters on groups and text). The panel works with any layer.
- **Where things are kept** — the OpenFill profile is `%APPDATA%\OpenFill for PhotoCraft` on Windows, `~/.config/openfill-photocraft` on Linux (or under `$XDG_CONFIG_HOME`), and `~/Library/Application Support/OpenFill for PhotoCraft` on macOS. The settings file is `openfill/config.json` inside the profile. Models stay in the ComfyUI model folders.

## Known limits

Local texture synthesis and managed native LaMa work at the crop's own resolution. Existing-server Big-LaMa uses the crop at up to 1536 pixels on its longest side. Smooth-background completion estimates lighting at a smaller working size and restores it to the crop dimensions. FIBO Dev reconstructs at about one megapixel, so large repairs can look softer than their surroundings.

- **Fill** with SD 1.5 or SDXL works at no less than 60 % (SD 1.5) or 75 % (SDXL) of full resolution, in overlapping windows when the selection is large. With **FLUX** or Qwen there are no windows yet: a large selection is drawn at about 1024 px on its long side and scaled up, so a 2000 px selection comes back at about half resolution.
- **Expand** draws the new area in one pass at about 1024 px with every model and scales it up: on a 3000 px canvas the new edges are drawn at about a third of full resolution and look soft. Expand in rounds on big images.
- **Create** makes images of up to 1024 px on the long side with SDXL (768 px with SD 1.5), in the shape you pick. As a layer in a larger selection it is scaled up to fit.
- **Generate** draws at the model's own size and fits the picture to the layer, so a layer much larger than the model's size looks soft; on the managed engine it draws at Create's sizes. With a server's model, a canvas or selection narrower than 1:4 or wider than 4:1 is drawn at 4:1 and stretched. Variations have no picker: they all go in as layers. The job stops if the document changes while it runs.
- **Select's preview** is not read while you work in PhotoCraft, so it can be out of date until the pointer is back over the panel. With two open documents of the same size that also look the same at every checked point (two nearly empty canvases, two versions of one picture), the preview cannot tell which one PhotoCraft copied.
- **Variations** of a Remove with LaMa or MAT are all the same, so Remove makes one.
- **Shadows and reflections** are found by the selection model and can be wrong: a metal rail under a glass table can be taken as an object's reflection, and a shadow that does not touch the object, or a reflection in a mirror beside it, is not found. FLUX 3 and RORem can paint a removed object's outline back on a plain backdrop; Local's repair, shown third there, usually does not.
- **Attached parts** can include a small patch of the object's own shadow, and very fine lines (painted rigging, power lines) are often left out.
- **ComfyUI's picture loader** can run out of address space after a few hundred different pictures in one session (ComfyUI 0.46). OpenFill then clears the server's picture cache, keeping models loaded, and repeats the job once.

## How it works

PhotoCraft has no plug-in system that can reach an AI backend yet, so OpenFill runs next to it:

- The launcher starts PhotoCraft with its **control channel** switched on (a local, password-protected connection for automation) and shows the OpenFill panel.
- The Filter menu entry is a tiny WebAssembly filter that changes nothing. Picking it leaves a history step named after it; OpenFill sees it, removes it, and brings the panel up.
- OpenFill reads the image and the selection through a merged duplicate (your document is not changed), runs ComfyUI, builds the result layers in a scratch document and copies them in with one command.

| Step | PhotoCraft commands |
|---|---|
| Read the image and selection | `image.duplicate` (merged), `select.saveSelection` into the duplicate, `channel.duplicate`, `app.save` |
| Build the result | `app.open` of a canvas-sized PNG per layer, `layer.copyToDocument`, `select.loadSelection`, `select.modify.expand` / `feather`, `layer.layerMask.revealSelection`, `layer.new.group` |
| Put it in the document | one `layer.copyToDocument` |
| Expand | `image.crop` past the canvas edges, then the steps made into one with `history.newSnapshot` and `history.selectSnapshot` |
| Keep and Discard | `history.deleteState` (only while the history is as OpenFill left it) |
| Menu entry | `plugin.install`, then `document.inspect` and `history.deleteState` |

Tests: `python -m unittest photocraft/tests/test_companion.py` (no PhotoCraft needed). With PhotoCraft running: `photocraft/e2e/run_e2e.py` (the panel's API) and `photocraft/e2e/run_bar_e2e.py` (the panel and the Filter menu). `photocraft/e2e/smoke_install.py` installs, starts and uninstalls it against a real PhotoCraft (the Windows CI job runs it).

## Credits and license

OpenFill for PhotoCraft is Apache-2.0 (see `LICENSE`). It runs on [ComfyUI](https://github.com/comfyanonymous/ComfyUI), [comfyui-inpaint-nodes](https://github.com/Acly/comfyui-inpaint-nodes) by Acly (LaMa, MAT and the Fooocus inpaint patch) and [ComfyUI-GGUF](https://github.com/city96/ComfyUI-GGUF) by city96 (the FLUX and Qwen GGUF files), which OpenFill adds to ComfyUI when a model needs them. The models belong to their authors under the licenses above. PhotoCraft is by its own authors; OpenFill is not affiliated with it.

The installer adds **Uninstall OpenFill for PhotoCraft** to the Windows Start menu, Linux app menu and macOS `~/Applications`. Open it and confirm; PhotoCraft, settings and models stay. The Mac installer and command-line uninstall passed on an M3; the confirmation dialog still needs a hands-on check.
