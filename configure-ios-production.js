#!/usr/bin/env node

/**
 * Cross-Platform Production Configuration Script
 * 
 * This script helps configure and validate the environment variables needed
 * for iOS and Android production builds to work properly with Google Maps API.
 */

require('dotenv').config();
const axios = require('axios');

const colors = {
  red: '\x1b[31m',
  green: '\x1b[32m',
  yellow: '\x1b[33m',
  blue: '\x1b[34m',
  magenta: '\x1b[35m',
  cyan: '\x1b[36m',
  reset: '\x1b[0m',
  bold: '\x1b[1m'
};

function log(color, message) {
  console.log(`${color}${message}${colors.reset}`);
}

function header(title) {
  console.log('\n' + '='.repeat(60));
  log(colors.bold + colors.cyan, `  ${title}`);
  console.log('='.repeat(60));
}

async function checkEnvironmentVariables() {
  header('CHECKING ENVIRONMENT VARIABLES');
  
  const requiredVars = [
    { name: 'GOOGLE_MAPS_API_KEY_IOS', description: 'Google Maps API key for iOS' },
    { name: 'GOOGLE_MAPS_API_KEY_ANDROID', description: 'Google Maps API key for Android' },
    { name: 'FIREBASE_PROJECT_ID', description: 'Firebase Project ID' },
    { name: 'FIREBASE_PRIVATE_KEY', description: 'Firebase Private Key' },
    { name: 'FIREBASE_CLIENT_EMAIL', description: 'Firebase Client Email' }
  ];
  
  let allGood = true;
  
  for (const envVar of requiredVars) {
    const value = process.env[envVar.name];
    if (value) {
      if (envVar.name.includes('API_KEY')) {
        log(colors.green, `✅ ${envVar.name}: Present (${value.length} chars)`);
      } else if (envVar.name.includes('PRIVATE_KEY')) {
        log(colors.green, `✅ ${envVar.name}: Present (redacted for security)`);
      } else {
        log(colors.green, `✅ ${envVar.name}: ${value}`);
      }
    } else {
      log(colors.red, `❌ ${envVar.name}: MISSING - ${envVar.description}`);
      allGood = false;
    }
  }
  
  return allGood;
}

function provideSetupInstructions() {
  header('SETUP INSTRUCTIONS');
  
  log(colors.yellow, '📝 To configure missing environment variables on Heroku:');
  console.log('');
  
  if (!process.env.GOOGLE_MAPS_API_KEY_IOS) {
    log(colors.cyan, '1. Set iOS Google Maps API Key:');
    console.log('   heroku config:set GOOGLE_MAPS_API_KEY_IOS=your-ios-api-key');
    console.log('');
  }
  
  if (!process.env.GOOGLE_MAPS_API_KEY_ANDROID) {
    log(colors.cyan, '2. Set Android Google Maps API Key:');
    console.log('   heroku config:set GOOGLE_MAPS_API_KEY_ANDROID=your-android-api-key');
    console.log('');
  }
  
  log(colors.yellow, '🔑 API Key Setup Tips:');
  console.log('   • Create separate API keys for iOS and Android');
  console.log('   • Add appropriate platform restrictions in Google Cloud Console');
  console.log('   • For iOS: Add your app bundle identifier (e.g., com.yourcompany.yourapp)');
  console.log('   • For Android: Add your app package name and SHA-1 fingerprint');
  console.log('');
  
  log(colors.yellow, '📱 iOS-specific considerations:');
  console.log('   • Ensure the API key has "Maps SDK for iOS" enabled');
  console.log('   • Ensure the API key has "Geocoding API" enabled');
  console.log('   • Test the API key with a simple geocoding request');
  console.log('');
}

async function testApiKeyEndpoint() {
  header('TESTING API KEY ENDPOINT');
  
  const endpoints = [
    process.env.BACKEND_URL_EU || 'https://wildscope-eu-9561557fae32.herokuapp.com',
    process.env.BACKEND_URL_US || 'https://wildscope-dev-9f390cc204f1.herokuapp.com'
  ];
  
  for (const endpoint of endpoints) {
    log(colors.blue, `🔍 Testing endpoint: ${endpoint}`);
    
    try {
      // Test health endpoint first
      const healthResponse = await axios.get(`${endpoint}/health`, { timeout: 10000 });
      if (healthResponse.status === 200) {
        log(colors.green, `✅ Health check passed for ${endpoint}`);
      }
    } catch (error) {
      log(colors.red, `❌ Health check failed for ${endpoint}: ${error.message}`);
      continue;
    }
    
    // Note: We can't test the actual API key endpoint without authentication
    // but we can check if it responds to unauthenticated requests appropriately
    try {
      const response = await axios.get(`${endpoint}/api/config/google-maps/ios`, {
        timeout: 10000,
        validateStatus: () => true // Don't throw on non-2xx status
      });
      
      if (response.status === 401 || response.status === 403) {
        log(colors.green, `✅ API key endpoint responding correctly (requires auth): ${endpoint}`);
      } else if (response.status === 500) {
        log(colors.yellow, `⚠️  API key endpoint reachable but may have config issues: ${endpoint}`);
      } else {
        log(colors.yellow, `⚠️  Unexpected response from API key endpoint: ${response.status}`);
      }
    } catch (error) {
      log(colors.red, `❌ API key endpoint test failed for ${endpoint}: ${error.message}`);
    }
  }
}

async function validateGoogleMapsApiKey() {
  header('VALIDATING GOOGLE MAPS API KEYS');
  
  const iosApiKey = process.env.GOOGLE_MAPS_API_KEY_IOS;
  const androidApiKey = process.env.GOOGLE_MAPS_API_KEY_ANDROID;
  
  let overallResult = true;
  
  // Test iOS API key
  if (!iosApiKey) {
    log(colors.red, '❌ Cannot validate iOS - API key not configured');
    overallResult = false;
  } else {
    log(colors.blue, '🍎 Testing iOS Google Maps API key with geocoding request...');
    
    try {
      const testResponse = await axios.get('https://maps.googleapis.com/maps/api/geocode/json', {
        params: {
          latlng: '37.7749,-122.4194', // San Francisco coordinates
          key: iosApiKey
        },
        timeout: 15000
      });
      
      if (testResponse.data.status === 'OK') {
        log(colors.green, '✅ iOS Google Maps API key is working correctly');
      } else if (testResponse.data.status === 'REQUEST_DENIED') {
        log(colors.red, `❌ iOS API key denied: ${testResponse.data.error_message || 'Check API restrictions'}`);
        overallResult = false;
      } else {
        log(colors.yellow, `⚠️  iOS API key test returned: ${testResponse.data.status}`);
        overallResult = false;
      }
    } catch (error) {
      log(colors.red, `❌ iOS API key validation failed: ${error.message}`);
      overallResult = false;
    }
  }
  
  // Test Android API key
  if (!androidApiKey) {
    log(colors.red, '❌ Cannot validate Android - API key not configured');
    overallResult = false;
  } else {
    log(colors.blue, '🤖 Testing Android Google Maps API key with geocoding request...');
    
    try {
      const testResponse = await axios.get('https://maps.googleapis.com/maps/api/geocode/json', {
        params: {
          latlng: '37.7749,-122.4194', // San Francisco coordinates
          key: androidApiKey
        },
        timeout: 15000
      });
      
      if (testResponse.data.status === 'OK') {
        log(colors.green, '✅ Android Google Maps API key is working correctly');
      } else if (testResponse.data.status === 'REQUEST_DENIED') {
        log(colors.red, `❌ Android API key denied: ${testResponse.data.error_message || 'Check API restrictions'}`);
        overallResult = false;
      } else {
        log(colors.yellow, `⚠️  Android API key test returned: ${testResponse.data.status}`);
        overallResult = false;
      }
    } catch (error) {
      log(colors.red, `❌ Android API key validation failed: ${error.message}`);
      overallResult = false;
    }
  }
  
  return overallResult;
}

function provideTroubleshootingTips() {
  header('TROUBLESHOOTING TIPS FOR MOBILE PRODUCTION');
  
  log(colors.yellow, '🔧 Common Mobile Production Issues:');
  console.log('');
  
  console.log('1. Authentication Failures:');
  console.log('   • Check Firebase configuration in mobile app');
  console.log('   • Verify Firebase Auth is working in production');
  console.log('   • Check if app package verification is blocking requests');
  console.log('');
  
  console.log('2. Network Issues:');
  console.log('   • Mobile production builds may have stricter network policies');
  console.log('   • Check if HTTPS is properly configured');
  console.log('   • Verify CORS settings allow your app origin');
  console.log('');
  
  console.log('3. API Key Issues:');
  console.log('   • iOS: Ensure bundle identifier is added to API key restrictions');
  console.log('   • Android: Ensure package name and SHA-1 fingerprint are added');
  console.log('   • Check if API key has proper Google services enabled');
  console.log('   • Verify rate limits are not exceeded');
  console.log('');
  
  console.log('4. Debugging Steps:');
  console.log('   • Check device logs for network errors (iOS: Xcode, Android: Logcat)');
  console.log('   • Monitor backend logs for incoming requests');
  console.log('   • Test with different build types (TestFlight/Play Console vs App Store/Play Store)');
  console.log('   • Use network monitoring tools to trace requests');
  console.log('');
}

async function main() {
  log(colors.bold + colors.magenta, '📱 Cross-Platform Production Configuration Checker');
  log(colors.magenta, 'This script helps diagnose and fix iOS and Android production issues');
  
  const envOk = await checkEnvironmentVariables();
  
  if (!envOk) {
    provideSetupInstructions();
  } else {
    log(colors.green, '\n✅ All required environment variables are configured');
  }
  
  await testApiKeyEndpoint();
  
  if (process.env.GOOGLE_MAPS_API_KEY_IOS || process.env.GOOGLE_MAPS_API_KEY_ANDROID) {
    await validateGoogleMapsApiKey();
  }
  
  provideTroubleshootingTips();
  
  header('SUMMARY');
  
  if (envOk && (process.env.GOOGLE_MAPS_API_KEY_IOS || process.env.GOOGLE_MAPS_API_KEY_ANDROID)) {
    log(colors.green, '✅ Configuration looks good! If you\'re still having issues:');
    console.log('   1. Check the mobile app authentication flow');
    console.log('   2. Monitor backend logs for specific error messages');
    console.log('   3. Test with a fresh app installation');
    console.log('   4. Verify platform-specific API key restrictions');
  } else {
    log(colors.yellow, '⚠️  Configuration needs attention. Follow the setup instructions above.');
  }
  
  console.log('\n📚 For more help, check the authentication guide: backend/AUTHENTICATION_GUIDE.md');
  console.log('🔗 GitHub Issues: Report specific errors with logs attached');
  console.log('');
}

// Run the script
if (require.main === module) {
  main().catch(error => {
    console.error('\n❌ Script failed:', error.message);
    process.exit(1);
  });
}

module.exports = {
  checkEnvironmentVariables,
  testApiKeyEndpoint,
  validateGoogleMapsApiKey
}; 