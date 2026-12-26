<p align="center"><img src="docs/images/icon.png" width="112" alt="Model Librarian"></p>

<h1 align="center">ComfyUI Model Librarian</h1>

<p align="center"><b>Finds the models your workflows need, and keeps the ones you have in order.</b></p>

<p align="center">
  <a href="https://registry.comfy.org/nodes/comfyui-model-librarian"><img src="https://img.shields.io/badge/Comfy%20Registry-comfyui--model--librarian-6c47ff" alt="Comfy Registry"></a>
  <a href="https://github.com/EY4O/ComfyUI-Model-Librarian/blob/main/LICENSE"><img src="https://img.shields.io/github/license/EY4O/ComfyUI-Model-Librarian?color=blue" alt="License"></a>
  <a href="https://ko-fi.com/looneth"><img src="https://img.shields.io/badge/Ko--fi-Support-FF813F?logo=ko-fi&logoColor=white" alt="Support on Ko-fi"></a>
</p>

A free model manager inside ComfyUI. Open a workflow and it finds the models you're missing, then downloads the ones you choose into the right folders. It works with your ComfyUI, Stability Matrix or Comfy Desktop models folder, and alongside [LoRA Manager](https://github.com/willmiao/ComfyUI-Lora-Manager).

![The Library: your LoRAs with previews, base models and update alerts](docs/images/library.png)

**[Install it](#-installation)** · [Website](https://librarian.eternalpose.io/) · [Guide](docs/GUIDE.md) · [Changelog](CHANGELOG.md)

## ✨ What it does

- 🔍 **Find missing models** — looks in the workflow's own links, your download history, HuggingFace, CivitAI and more, then downloads what you choose.
- 🩺 **Check every workflow** — see which saved workflows are missing models, and fix paths to models that moved.
- 🖼️ **Browse your library** — previews, trigger words, ratings and notes, and a sort by what you use most.
- ⬆️ **Keep up to date** — spots newer versions on CivitAI, and shows one next to yours before you download it.
- 🗂️ **Sort by base model** — files models into `Illustrious/`, `Flux/`, `Qwen/` and so on. You see the plan first, and can undo it.
- 🧬 **Turn images into recipes** — drop in an AI image or ComfyUI video to see its prompt, settings and models, then load it into your workflow.
- 💾 **Save SSD space** — moves models you rarely use to another drive, where they still work under the same names.
- ⚡ **Load from your fastest drive** — if your models live on a slow drive, copy the ones a workflow uses to a fast one in one click. The originals stay where they are.
- ♻️ **Clear out duplicates** — finds identical copies and unfinished downloads.
- 🧹 **Tidy the canvas** — lines up a messy workflow, or lays it out again from its connections.

There are also nodes for your characters, LoRA strength comparisons, sharing a workflow with its models, and more: **[everything it can do](docs/GUIDE.md)**.

## 📸 Screenshots

| | |
|---|---|
| ![Missing models](docs/images/workflow.png) **Missing models** — found, with a source for each | ![All saved workflows](docs/images/health.png) **Saved workflows** — which ones need something |
| ![A recipe](docs/images/recipes.png) **Recipes** — what made an image, and what you're missing | ![Two versions compared](docs/images/compare.png) **Updates** — the new version next to yours |
| ![Organize](docs/images/organize.png) **Organize** — the plan, before anything moves | ![Storage](docs/images/storage.png) **Storage** — what could leave your SSD |

<sub>Screenshots use sample models and pictures.</sub>

## 📦 Installation

1. In ComfyUI, open **Manager → Custom Nodes Manager** and search for `Model Librarian`.
2. Click **Install**, then restart ComfyUI.

It needs no extra Python packages.

<details>
<summary><b>Other ways to install</b></summary>

**Comfy CLI:**

```bash
comfy node install comfyui-model-librarian
```

**By hand:**

```bash
cd ComfyUI/custom_nodes
git clone https://github.com/EY4O/ComfyUI-Model-Librarian.git
```

Setting it up with Stability Matrix or Comfy Desktop is in the [guide](docs/GUIDE.md#using-it-with-stability-matrix--comfy-desktop).
</details>

## 🚀 Getting Started

1. Click **Library** in the ComfyUI toolbar, open **Settings** and add your CivitAI API key (on civitai.com: **Account settings → API Keys**). CivitAI downloads need it, and some HuggingFace models need a HuggingFace token.
2. Open a workflow. If it's missing models, choose **Workflow → Get what's missing**, look at the list, then **Download**.
3. Choose **Library → Fetch metadata** to get previews and trigger words for the models you already have.

New to ComfyUI? **Templates → comfyui-model-librarian** has four example workflows to start from.

## 🤝 Works with the rest of the suite

Model Librarian works on its own. With these two, it does more:

- **[Model Librarian Gallery](https://github.com/EY4O/Model-Librarian-Gallery)** shows every picture you've made and what made it, and sends its workflow back to ComfyUI.
- **[Model Librarian for Chrome](https://github.com/EY4O/Chrome-Model-Librarian)** shows which models you already have while you browse CivitAI, and sends downloads here.

---

## 🧪 Development

Tests and publishing are described in **[docs/DEVELOPMENT.md](docs/DEVELOPMENT.md)**. Issues and pull requests are welcome; please run the test suite before opening a PR.

## 🙏 Credits

[Stability Matrix](https://github.com/LykosAI/StabilityMatrix), [LoRA Manager](https://github.com/willmiao/ComfyUI-Lora-Manager), [ComfyUI-GGUF](https://github.com/city96/ComfyUI-GGUF), [ComfyUI-Manager](https://github.com/Comfy-Org/ComfyUI-Manager)'s model list, and the CivitAI, HuggingFace and [CivArchive](https://civarchive.com) APIs.

## ☕ Support

If Model Librarian saves you time (or disk space), you can support its development:

[![Support me on Ko-fi](https://ko-fi.com/img/githubbutton_sm.svg)](https://ko-fi.com/looneth)

## 📄 License

[MIT](LICENSE)
