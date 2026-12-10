// PyroNet Node-RED settings (separate from your own ~/.node-red).
// Start with:  node-red -u PyroNet-main/nodered      (or run_pyronet.ps1)
//   editor     http://localhost:1880/
//   dashboard  http://localhost:1880/dashboard   (also from a phone: http://<this PC>:1880/dashboard)
//   MQTT       port 1883 (Aedes broker inside the flow)
module.exports = {
    uiPort: process.env.PORT || 1880,
    uiHost: "0.0.0.0",
    flowFile: "flows.json",
    flowFilePretty: true,
    credentialSecret: false,
    mqttReconnectTime: 5000,
    logging: { console: { level: "info", metrics: false, audit: false } },
    editorTheme: { projects: { enabled: false }, tours: false, header: { title: "PyroNet" } },
    functionExternalModules: false,
    functionGlobalContext: {},
    diagnostics: { enabled: false },
    telemetry: { enabled: false },
    exportGlobalContextKeys: false,
    externalModules: { autoInstall: false, palette: { allowInstall: true } }
};
