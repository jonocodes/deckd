{
  lib,
  # 3.12 rather than the 3.11 floor: nixos-unstable's python311 package
  # set has packages (sphinx-hook among aiohttp's test deps) that no
  # longer support 3.11. CI runs the main ladder on the declared 3.11
  # floor and a pytest + smoke job on this 3.12 build.
  python312,
  buildNpmPackage,
  makeWrapper,
  glib,
  xdotool,
  wl-clipboard,
  xclip,
  libxkbcommon,
  # The flake passes its own (ADR-0013); a bare callPackage is unversioned.
  version ? "0+unknown",
}:

let
  # The Vite/React client, built once and served by the daemon at /.
  client = buildNpmPackage {
    pname = "deckd-client";
    # Constant on purpose: this only names store paths, and the daemon carries
    # the real version (ADR-0013). A per-commit version here would rename the
    # npm-deps fetch every commit and re-download every dependency.
    version = "0";

    src = lib.fileset.toSource {
      root = ../client;
      fileset = lib.fileset.unions [
        ../client/index.html
        ../client/gallery.html
        ../client/screenshots.html
        ../client/help.html
        ../client/package.json
        ../client/package-lock.json
        ../client/tsconfig.json
        ../client/vite.config.ts
        ../client/.env.production
        ../client/src
        ../client/public
      ];
    };

    npmDepsHash = "sha256-+5bKr2GIs9D0enDyTWLvn9W7NXjTxE13SCY9O3T9pWk=";
    npmBuildScript = "build";

    installPhase = ''
      runHook preInstall
      mkdir -p $out/share/deckd/client
      cp -r dist/. $out/share/deckd/client/
      runHook postInstall
    '';
  };

  python = python312;
in
python.pkgs.buildPythonApplication {
  pname = "deckd";
  inherit version;

  pyproject = true;
  src = lib.fileset.toSource {
    root = ./..;
    fileset = lib.fileset.unions [
      ../pyproject.toml
      ../LICENSE
      ../daemon
    ];
  };

  build-system = with python.pkgs; [
    setuptools
    setuptools-scm
  ];
  # No .git in the store source: hand setuptools-scm the version instead.
  env.SETUPTOOLS_SCM_PRETEND_VERSION = version;

  dependencies = with python.pkgs; [
    aiohttp
    pyyaml
    ruamel-yaml
    pydantic
    watchfiles
    psutil
    dbus-fast
    evdev
  ];

  nativeBuildInputs = [ makeWrapper ];

  postInstall = ''
    mkdir -p $out/share/deckd $out/lib/udev/rules.d
    cp -r ${../decks} $out/share/deckd/decks
    cp -r ${client}/share/deckd/client $out/share/deckd/client
    install -m 0644 ${../packaging/udev/70-deckd-uinput.rules} \
      $out/lib/udev/rules.d/70-deckd-uinput.rules

    # `nix run` out of the box: serve the bundled client and decks.
    # Operators override either with later flags (last one wins), and the
    # modules pass a writable --decks-dir for live editing.
    wrapProgram $out/bin/deckd \
      --prefix PATH : ${lib.makeBinPath [ glib xdotool wl-clipboard xclip ]} \
      --set-default DECKD_LIBXKBCOMMON ${libxkbcommon}/lib/libxkbcommon.so.0 \
      --add-flags "--client-dist $out/share/deckd/client" \
      --add-flags "--decks-dir $out/share/deckd/decks"
  '';

  pythonImportsCheck = [ "deckd" ];

  meta = {
    description = "App-aware touch control surface daemon";
    homepage = "https://github.com/jonocodes/deckd";
    license = lib.licenses.gpl3Plus;
    mainProgram = "deckd";
    platforms = lib.platforms.linux;
  };
}
