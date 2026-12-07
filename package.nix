{
  lib,
  buildHomeAssistantComponent,
}:

buildHomeAssistantComponent rec {
  owner = "VolanDeVovan";
  domain = "prana_ble";
  version = "0.2.1";

  src = lib.fileset.toSource {
    root = ./.;
    fileset = ./custom_components;
  };

  # No dependencies: bleak, bleak-retry-connector and habluetooth already
  # come with Home Assistant's own Bluetooth integration.

  meta = {
    description = "Home Assistant integration for Prana recuperators over Bluetooth LE";
    homepage = "https://github.com/VolanDeVovan/prana-ble";
    changelog = "https://github.com/VolanDeVovan/prana-ble/releases/tag/v${version}";
    license = lib.licenses.mit;
  };
}
