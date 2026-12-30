# Third-party notices

Nova is released under the PolyForm Noncommercial License 1.0.0 (see [LICENSE](LICENSE)). It includes code ported or adapted
from the projects below, and it downloads models made by others. What came from them stays under their own licences, whose
notices are kept here.

## Code ported or adapted into Nova

### Freefall

- Source: https://github.com/walidboulanouar/freefall (upstream commit e369e3e)
- Licence: MIT
- What Nova uses: the action safety rules and word lists, the Accessibility reader and element resolver, input
  and keyboard layout handling, takeover detection, the pointer lane, drawing, screen capture checks, the
  instant-command grammar, the model provider adapters and key storage, the Demo model, the doctor and self-test,
  signed updates, the MCP server verbs, live voice parts, the installer checks, the CI gate and the speed bench.
  Each ported file names its Freefall source in its header.

```
MIT License

Copyright (c) 2026 Freefall contributors

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

### Hermes Agent

- Source: Hermes Agent by Nous Research, https://github.com/NousResearch/hermes-agent
- Licence: MIT, Copyright (c) 2025 Nous Research
- What Nova uses: the memory entry format, size limits and tolerant matching (`novakit/brain/memory/memory.py`),
  the injection scan, the skill store rules (`novakit/brain/memory/skills.py`), the learning step
  (`novakit/brain/memory/reflect.py`), FTS5 query sanitizing (`novakit/core/store.py`) and the approach to context
  compaction (`novakit/brain/compact.py`).

```
MIT License

Copyright (c) 2025 Nous Research

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

### mlx-audio and Kyutai's Mimi

- Source: mlx-audio by Prince Canuma, https://github.com/Blaizzy/mlx-audio, and the Mimi decoder modules in it by
  Kyutai, https://github.com/kyutai-labs/moshi
- Licence: MIT, Copyright (c) 2024 Prince Canuma; Copyright (c) Kyutai, all rights reserved
- What Nova uses: the Pocket TTS network, reduced to the speaking half (`novakit/voice/speak/pocket_net.py`), and how
  text is prepared for it (`novakit/voice/speak/pocket.py`).

```
MIT License

Copyright (c) 2024 Prince Canuma

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

### Simple Icons

The Anthropic, Google Gemini and OpenRouter marks in `novakit/ui/web/logos` use the paths of Simple Icons
(https://simpleicons.org), CC0 1.0. The marks stay trademarks of their owners and only name each provider in setup.

### Google Sans Flex

- Source: https://github.com/googlefonts/googlesans-flex
- Licence: SIL Open Font License 1.1, Copyright 2015 The Google Sans Flex Authors; the whole text is in
  [docs/fonts/OFL.txt](docs/fonts/OFL.txt)
- What Nova uses: the headings of the website (`docs/fonts/google-sans-flex-round.woff2`), reduced to Latin letters, the round
  shape and the weights 400 to 700. The app does not use it.

## Software and models Nova uses but does not include

These are installed from `requirements.txt` or downloaded during setup. They are not part of
this repository; their own licences apply.

| Name | Used for | Licence |
|---|---|---|
| Pocket TTS, by Kyutai (https://huggingface.co/kyutai/pocket-tts): 8-bit MLX weights from huggingface.co/mlx-community/pocket-tts-8bit (revision ee0d088c), tokenizer and voices from huggingface.co/kyutai/pocket-tts-without-voice-cloning (revision d4fdd22a), downloaded during setup | the local voice | CC-BY-4.0, with the note below |
| Fluid Speech Pro, by FluidVoice (https://huggingface.co/FluidVoice-Labs/fluid-speech-pro-mlx, revision aeb1d4e4, 8-bit weights, clean mode and its loader `fluid_speech_mlx.py`), downloaded during setup; built on NVIDIA Parakeet TDT 0.6B v3 and Moondream Parakeet Ultra | speech recognition (the default) | CC-BY-4.0, with the NOTICE below |
| Parakeet TDT 0.6B v2 and v3, by NVIDIA (MLX conversions by mlx-community) | speech recognition | CC-BY-4.0 |
| parakeet-mlx | running Parakeet with MLX | Apache 2.0 |
| Canary 180M Flash, by NVIDIA (optional) | speech recognition | CC-BY-4.0 |
| Whisper small and large-v3 turbo, by OpenAI (optional, ONNX conversions) | speech recognition | MIT |
| CAM++ speaker model, from 3D-Speaker (https://github.com/modelscope/3D-Speaker) | voice ID | Apache 2.0 |
| sherpa-onnx (https://github.com/k2-fsa/sherpa-onnx) | running the voice ID model | Apache 2.0 |
| d1-2B, by Liquid AI (4-bit MLX conversion by Liquid AI), downloaded separately | the local decision model | LFM Open License v1.0: free, also for commercial use, by anyone with under 10 million US dollars of yearly revenue |
| mlx-vlm | running d1-2B with MLX | MIT |
| Pillow | needed by mlx-vlm | MIT-CMU |
| MLX and mlx-lm, by Apple | running models on Apple silicon | MIT |
| PyObjC | macOS frameworks from Python | MIT |

Fluid Speech Pro NOTICE (attribution as the model asks; licence text: https://creativecommons.org/licenses/by/4.0/).
Nova does not change the model: it loads the published 8-bit weights, and clean mode is the model's own optional
adapter. Nova uses no code from the FluidVoice app; the loader ships with the model and runs from the model folder.

```
Fluid Speech Pro
Copyright (c) 2026 FluidVoice. Licensed under CC BY 4.0 (see LICENSE).

This model is built on:
- NVIDIA Parakeet TDT 0.6B v3 (https://huggingface.co/nvidia/parakeet-tdt-0.6b-v3), CC BY 4.0, NVIDIA Corporation.
- Moondream Parakeet Ultra (https://huggingface.co/moondream/parakeet-ultra), CC BY 4.0, Moondream.

Attribution for use: "Fluid Speech Pro by FluidVoice. Built on NVIDIA Parakeet TDT 0.6B v3 and Moondream Parakeet Ultra."
```

Pocket TTS (licence text: https://creativecommons.org/licenses/by/4.0/). Nova does not change the weights, and leaves
out the part that can copy a voice from a recording. The voices come from https://huggingface.co/kyutai/tts-voices:
"alba" is performed by Alba MacKenna (CC BY 4.0); "javert" was given to Kyutai's Unmute Voice Donation Project (CC0);
"fantine" is speaker p244 of the Voice Cloning Toolkit (VCTK) corpus, University of Edinburgh
(https://datashare.ed.ac.uk/handle/10283/3443, CC BY 4.0); "cosette" is from the Expresso dataset
(https://speechbot.github.io/expresso/, CC BY-NC 4.0: non-commercial use only, like Nova itself).
The short samples in `novakit/ui/web/voices` that setup plays were spoken by Pocket TTS with these voices.
Kyutai's terms forbid unlawful, harmful or deceptive use, and imitating a person's voice without their consent.
