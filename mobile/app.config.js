// Adds Firebase's config file to the Android app, which push needs (ADR 0036). The file
// stays out of git (the repository is public): on EAS it comes from the file variable
// GOOGLE_SERVICES_JSON, and locally from ./google-services.json if it's there. Without
// either, the app builds as before and simply gets no push on Android.
const fs = require('fs');

module.exports = ({ config }) => {
  const file =
    process.env.GOOGLE_SERVICES_JSON ||
    (fs.existsSync('./google-services.json') ? './google-services.json' : undefined);
  return file ? { ...config, android: { ...config.android, googleServicesFile: file } } : config;
};
