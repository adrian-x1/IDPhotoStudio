# Third-party notices

## HivisionIDPhotos

Upstream authors and contributors retain copyright in the model and code.
The project's published attribution names **Zeyi Lin and the SwanLab Team**.
[Project and author attribution](https://github.com/Zeyi-Lin/HivisionIDPhotos/blob/5c191e2577f14755a69d9df6db415fab23aca484/README.md#L421-L431)

### Hivision MODNet model weights

- File and version: `hivision_modnet.onnx`, `hivision_modnet_V1.0` (`pretrained-model`). [Original release](https://github.com/Zeyi-Lin/HivisionIDPhotos/releases/tag/pretrained-model)
- SHA-256: `7e0cb9a2a841b426dd0daf1a788ec398dab059bc039041d62b15636c0783bc56`
- License and distribution basis: Apache-2.0. The official Hugging Face Space linked by the upstream project includes the identical weights under its repository-wide Apache-2.0 license. The SHA-256 matches the Space's Git LFS object ID and the GitHub release file. IDPhotoStudio bundles those same weights without modification under the redistribution terms in section 4. [Space weights and LFS record](https://huggingface.co/spaces/TheEeeeLin/HivisionIDPhotos/blob/2bd7a1404252cd1794d58cc134aeb1177b2de36c/hivision/creator/weights/hivision_modnet.onnx) · [Space license](https://huggingface.co/spaces/TheEeeeLin/HivisionIDPhotos/blob/2bd7a1404252cd1794d58cc134aeb1177b2de36c/LICENSE)

### Adapted inference code

IDPhotoStudio adapts the input preparation and soft alpha output from
`read_modnet_image` and `get_modnet_matting` in
`hivision/creator/human_matting.py` at commit
`5c191e2577f14755a69d9df6db415fab23aca484`. The adaptation accepts Pillow RGB
input, uses IDPhotoStudio's cached CPU session, and returns an alpha channel
for the existing compositing pipeline. [Upstream code](https://github.com/Zeyi-Lin/HivisionIDPhotos/blob/5c191e2577f14755a69d9df6db415fab23aca484/hivision/creator/human_matting.py) · [Upstream license](https://github.com/Zeyi-Lin/HivisionIDPhotos/blob/5c191e2577f14755a69d9df6db415fab23aca484/LICENSE)

The full upstream license text accompanies this notice in
[`licenses/HivisionIDPhotos-LICENSE.txt`](licenses/HivisionIDPhotos-LICENSE.txt).
