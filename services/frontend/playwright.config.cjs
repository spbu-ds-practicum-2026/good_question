const {defineConfig} = require('@playwright/test');
module.exports = defineConfig({
  testDir: './tests/browser',
  use: {baseURL:'http://127.0.0.1:5500', viewport:{width:1280,height:900}},
  webServer: {
    command:'python3 -m http.server 5500 --bind 127.0.0.1 --directory .',
    url:'http://127.0.0.1:5500',
    reuseExistingServer:false
  },
  reporter:'list'
});
