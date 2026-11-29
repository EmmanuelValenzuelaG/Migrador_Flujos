import { defineConfig } from '@playwright/test'
export default defineConfig({
  testDir:'./e2e', fullyParallel:false, workers:1, retries:0,
  reporter:[['list'],['json',{outputFile:'../../browser-results.json'}]],
  use:{baseURL:'http://127.0.0.1:55481',headless:true,screenshot:'only-on-failure'},
  webServer:{command:`"${process.env.TEST_PYTHON || 'python'}" ../tests/browser_server.py`,url:'http://127.0.0.1:55481/login',reuseExistingServer:false},
})
