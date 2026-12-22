// Which releases this app updates itself from. EACH BRANCH HAS ITS OWN; do not copy this file between branches:
//   hackathon  the frozen Microscopy Hackathon 3 app: only its own releases (there: hackathonChannel in updater.mjs)
//   main       EDMORE: only EDMORE releases, never the hackathon ones
//   nomad      null: no updates, the NOMAD server decides what runs
// All releases are in one repository, so the installer's name and the app id keep the apps apart. An EDMORE installer
// must be named "EDMORE..." and carry this app id (productName and appId in package.json) before one is released.
export const updateChannel = Object.freeze({
  repository: 'ben-mengz/EDMORE',
  tag: /^v(\d+\.\d+\.\d+)$/,
  product: /^EDMORE[ .-]/i,
  bundleId: 'org.edmore.desktop',
})
