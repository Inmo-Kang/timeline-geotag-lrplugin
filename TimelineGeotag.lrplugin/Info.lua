--[[
Info.lua
Adobe Lightroom Classic plug-in manifest for TimelineGeotag.lrplugin.
]]

return {
    LrSdkVersion = 10.0,
    LrSdkMinimumVersion = 6.0,

    LrToolkitIdentifier = "com.inmokang.timelinegeotag",
    LrPluginName = LOC "$$$/TimelineGeotag/Plugin/Name=Timeline Geotag",
    LrPluginInfoUrl = "https://github.com/Inmo-Kang/timeline-geotag-lrplugin",

    LrInitPlugin = "PluginInit.lua",
    LrPluginInfoProvider = "PluginInfoProvider.lua",

    LrLibraryMenuItems = {
        {
            title = LOC "$$$/TimelineGeotag/Menu/GeotagFromTimeline=Geotag from Google Timeline / GPX...",
            file = "GeotagDialog.lua",
        },
    },

    VERSION = {
        major = 1,
        minor = 2,
        revision = 0,
        build = 1,
    },
}
