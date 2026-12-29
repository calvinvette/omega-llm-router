// Disposable realm only. Never write authorization URLs, codes or credentials to logs.
const { chromium } = require('playwright')
const [url, code, password] = JSON.parse(require('node:fs').readFileSync(0, 'utf8'))
const origin = new URL(url).origin
if (new URL(url).hostname !== '127.0.0.1') process.exit(2)

async function approve() {
  const browser = await chromium.launch({
    headless: true,
    executablePath: process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH || undefined
  })
  try {
    const page = await browser.newPage()
    page.setDefaultTimeout(8000)
    await page.route('**/*', route => new URL(route.request().url()).origin === origin
      ? route.continue() : route.abort())
    async function submit() {
      const button = page.locator('button[type=submit]:not([name=cancel]),input[type=submit]:not([name=cancel])').first()
      await Promise.all([page.waitForNavigation(), button.click()])
    }
    await page.goto(url)
    await page.fill('input[name=device_user_code]', code)
    await submit()
    await page.fill('#username', 'tester')
    await page.fill('#password', password)
    await submit()
    await page.locator('[name=accept]').waitFor()
    await submit()
    await page.locator('form').waitFor({state: 'detached'})
  } finally {
    await browser.close()
  }
}
approve().catch(err => {
  console.error('Device approval failed in the isolated browser', err.name, err.stack?.split('\n').find(l => l.includes('device.cjs:'))?.trim())
  process.exitCode = 1
})
