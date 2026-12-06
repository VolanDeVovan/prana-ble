{
  description = "Prana BLE - Home Assistant integration for Prana recuperators over Bluetooth LE";

  inputs.nixpkgs.url = "github:NixOS/nixpkgs/nixos-unstable";

  outputs =
    { self, nixpkgs }:
    let
      systems = [
        "x86_64-linux"
        "aarch64-linux"
      ];
      forAll = f: nixpkgs.lib.genAttrs systems (system: f nixpkgs.legacyPackages.${system});

      # Test against the Home Assistant that nixpkgs ships, with exactly the
      # Python packages it would use at runtime: no extra PyPI dependencies.
      testEnv =
        pkgs:
        pkgs.home-assistant.python3Packages.python.withPackages (
          ps:
          [
            ps.homeassistant
            ps.pytest
            ps.pytest-asyncio
            ps.pytest-freezer
            ps.pytest-homeassistant-custom-component
          ]
          ++ (pkgs.home-assistant.getPackages "bluetooth" ps)
        );
    in
    {
      packages = forAll (pkgs: {
        default = pkgs.callPackage ./package.nix { };
      });

      devShells = forAll (pkgs: {
        default = pkgs.mkShell {
          packages = [
            (testEnv pkgs)
            pkgs.ruff
          ];
        };
      });

      checks = forAll (pkgs: {
        package = self.packages.${pkgs.stdenv.hostPlatform.system}.default;
      });
    };
}
