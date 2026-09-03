import os

metro_content = """// metro.config.js
const { getDefaultConfig } = require("expo/metro-config");
const path = require('path');
const { FileStore } = require('metro-cache');

const config = getDefaultConfig(__dirname);

// Use a stable on-disk store (shared across web/android)
const root = process.env.METRO_CACHE_ROOT || path.join(__dirname, '.metro-cache');
config.cacheStores = [
  new FileStore({ root: path.join(root, 'cache') }),
];

// Configure resolver to prioritize browser builds and alias axios to its browser bundle
config.resolver = config.resolver || {};
config.resolver.resolverMainFields = ['react-native', 'browser', 'main'];

config.resolver.extraNodeModules = {
  ...(config.resolver.extraNodeModules || {}),
  axios: require.resolve('axios/dist/browser/axios.cjs'),
};

// Reduce the number of workers to decrease resource usage
config.maxWorkers = 2;

module.exports = config;
"""

metro_paths = [
    r"D:\project\Inventory App_Offline_HUB\inventory\frontend\metro.config.js",
    r"D:\inventory\frontend\metro.config.js",
]

for p in metro_paths:
    if os.path.exists(p):
        with open(p, "w", encoding="utf-8") as f:
            f.write(metro_content)
        print(f"Updated {p}")
