# SharpEmu Demo

<p align="center">
  <img src="./static/icon0.png" width=30% height=30% />
</p>

<p align="center">
  A small Breakout game for the PS5, shipped as a PS5 package.
</p>

It needs no data files. The font, graphics and game logic are all in the source. The game draws on the CPU into a 480x270 buffer and scales it 4x into a 1920x1080 tiled VideoOut buffer.

<p align="center">
  <img src="./game.png" width=100% height=100% />
</p>

## Controls

When nobody is playing, the game plays itself.

| Action | Controller | SharpEmu keyboard |
| --- | --- | --- |
| Start / launch the ball | Cross | Z or Enter |
| Move the paddle | Left stick or D-pad | Arrow keys or A/D |
| Back to the demo screen | Options | Tab |

## PS5 Pro

`param.json` sets the PS5 Pro enhanced bit (`0x00400000`) in `attribute3`. When `sceKernelIsTrinityMode` reports Pro mode, the game asks VideoOut for 119.88 Hz output (`sceVideoOutIsOutputSupported` and `sceVideoOutConfigureOutput` with mode `0xF`). If the display supports it, the game flips every vblank at 120 fps; otherwise it stays at 60 fps. In Pro mode the HUD shows `PRO` next to the frame counter.

In SharpEmu, pick the PS5 Pro console model. The 119.88 Hz mode is offered only when the host display runs at 119 Hz or more.

## Layout

| Path | Contents |
| --- | --- |
| `src/game.c`, `src/game.h` | Game logic and drawing, with no platform code |
| `src/main.c` | PS5 entry point, VideoOut, pad input and timing |
| `static/` | Metadata, icons and background, copied into `sce_sys/` |
| `build.py` | Builds the app folder and, with `--pkg`, the package |
| `ps5_elf.py` | Rewrites the linker output into the PS5 executable layout and checks it |
| `pkg.py` | Writes the PS5 package |

## Building

The build needs Python 3, [ps5-payload-sdk](https://github.com/ps5-payload-dev/sdk) (v0.43) and LLVM 18 or newer. It does not use the SDK's libc or startup files, so the ELF only imports `libkernel`, `libSceVideoOut`, `libSceSystemService`, `libSceUserService` and `libScePad`.

`eboot.bin` uses the layout of retail PS5 executables. After linking, `ps5_elf.py` rewrites the linker output:

- the ELF type becomes `0xFE10`, with the FreeBSD OSABI (9) and PS5 ABI version (2);
- the code segment is execute-only and every segment starts on a 16 KiB page;
- imports are named `NID#library#module` and declared through the PS5 module and library entries of the dynamic table;
- a process parameter segment is added.

Code and data bytes are not changed. The build then checks the result against the rules PS5 loaders apply, and the SDK's `make_fself.py` wraps it in a fake SELF.

Imports use NIDs, the same values the SDK's `prospero-nid` tool computes from the function names. The build links against temporary stubs with the original library names; they are not part of the app folder.

```sh
export PS5_PAYLOAD_SDK=/opt/ps5-payload-sdk
python3 build.py /path/to/sharpemu-demo --pkg /path/to/IV0000-SEMU00001_00-SHARPEMUDEMO0000.pkg
```

The output folder and the package must be outside the repository. SharpEmu opens the folder like a game dump:

```text
sharpemu-demo/
  eboot.bin
  sce_sys/
    param.json
    icon0.png
    pic0.png
```

## Package

`IV0000-SEMU00001_00-SHARPEMUDEMO0000.pkg` is a fake PS5 package with the same files, named after its content ID like retail packages. Its layout is:

- an `\x7FFIH` header, marked as a fake package;
- a CNT container with `param.json`, `icon0.png` and `pic0.png`;
- a plain outer PFS (seed `PPRPLAIN-NOAUTH!`) holding `pfs_image.dat` and `naps_pkg_layout.dat`;
- an inner PFS image under `uroot/`, stored uncompressed in 256 KiB NAPS blocks.

The package is not signed. SharpEmu lists it in the game library and runs it in place, without installing it. The package has not been tested on PS5 hardware.

## CI

Every push and pull request builds the package and the app folder, and uploads them as the `sharpemu-demo` and `sharpemu-demo-app` artifacts. Every push to the default branch also publishes a release tagged with the short commit hash, with `IV0000-SEMU00001_00-SHARPEMUDEMO0000.pkg` and `SEMU00001.zip` attached. The zip holds the app folder without a package: `SEMU00001/eboot.bin` and `SEMU00001/sce_sys/`. SharpEmu downloads that package during its build: set `SharpEmuDemoTag` in `SharpEmu.CLI.csproj` to the release tag.

## Trademarks

Not affiliated with or endorsed by Sony Interactive Entertainment. PlayStation and PS5 are trademarks of Sony Interactive Entertainment Inc.

## License

Code: GPL-2.0-or-later. See [LICENSE](LICENSE.txt).
