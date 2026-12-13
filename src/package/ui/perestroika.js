// The DSM window: an iframe with the page. Perestroika has nothing else to do in the DSM page.
Ext.ns("labs.morcatt.perestroika");

(function () {
  const NS = labs.morcatt.perestroika;
  const BASE = "/webman/3rdparty/Perestroika/";

  NS.version = "__VERSION__";

  Ext.define("labs.morcatt.perestroika.Instance", {
    extend: "SYNO.SDS.AppInstance",
    appWindowName: "labs.morcatt.perestroika.AppWindow",
    constructor: function () {
      this.callParent(arguments);
    }
  });

  Ext.define("labs.morcatt.perestroika.AppWindow", {
    extend: "SYNO.SDS.AppWindow",
    constructor: function (config) {
      this.callParent([Ext.apply({
        resizable: true, maximizable: true, minimizable: true,
        width: 1080, height: 720, minWidth: 720, minHeight: 480,
        layout: "fit", border: false,
        items: [{
          xtype: "box",
          autoEl: { tag: "iframe", src: BASE + "index.html?v=" + NS.version, frameborder: "0", style: "width:100%;height:100%;border:none;" }
        }]
      }, config)]);
    }
  });

  NS.openPackageCenter = function () {
    SYNO.SDS.AppLaunch("SYNO.SDS.PkgManApp.Instance");
  };
})();
