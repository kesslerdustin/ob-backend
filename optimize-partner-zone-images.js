/**
 * Script to optimize partner zone images in Firebase Storage
 * Usage: node optimize-partner-zone-images.js [--dry-run] [--backup] [--max-size=1500] [--quality=85]
 * 
 * This script downloads all partner zone images, optimizes them (resize + compress),
 * and uploads the optimized versions back to Firebase Storage.
 */

require('dotenv').config();
const admin = require('firebase-admin');
const fs = require('fs');
const path = require('path');
const os = require('os');
const sharp = require('sharp');
const mime = require('mime-types');

// Initialize Firebase Admin
if (!admin.apps.length) {
  admin.initializeApp({
    credential: admin.credential.cert({
      projectId: process.env.FIREBASE_PROJECT_ID,
      privateKey: process.env.FIREBASE_PRIVATE_KEY.replace(/\\n/g, '\n'),
      clientEmail: process.env.FIREBASE_CLIENT_EMAIL,
    }),
    databaseURL: 'https://outdoor-bible.firebaseio.com'
  });
}

const storage = admin.storage();
const bucket = storage.bucket(process.env.FIREBASE_STORAGE_BUCKET || 'outdoor-bible.appspot.com');

// Configuration
const config = {
  maxSize: 1500,        // Max width/height in pixels
  quality: 85,          // JPEG quality (1-100)
  webpQuality: 80,      // WebP quality (1-100)
  pngCompressionLevel: 6, // PNG compression (0-9)
  dryRun: false,        // If true, only analyze without making changes
  createBackup: false,  // If true, create backup copies before optimizing
  tempDir: path.join(os.tmpdir(), 'pz-image-optimization'),
  supportedFormats: ['.jpg', '.jpeg', '.png', '.webp'],
  partnerZonePrefix: 'images/partner-zones/',
  batchSize: 5,         // Process images in batches to avoid memory issues on Heroku
  maxConcurrent: 2,     // Max concurrent image processing (Heroku memory limit)
  timeoutMinutes: 25    // Heroku has 30min timeout for one-off dynos
};

/**
 * Parse command line arguments
 */
function parseArgs() {
  const args = process.argv.slice(2);
  
  for (const arg of args) {
    if (arg === '--dry-run') {
      config.dryRun = true;
    } else if (arg === '--backup') {
      config.createBackup = true;
    } else if (arg.startsWith('--max-size=')) {
      config.maxSize = parseInt(arg.split('=')[1]);
    } else if (arg.startsWith('--quality=')) {
      config.quality = parseInt(arg.split('=')[1]);
    } else if (arg === '--help') {
      showHelp();
      process.exit(0);
    }
  }
  
  // Validate config
  if (config.maxSize < 100 || config.maxSize > 4000) {
    throw new Error('Max size must be between 100 and 4000 pixels');
  }
  if (config.quality < 1 || config.quality > 100) {
    throw new Error('Quality must be between 1 and 100');
  }
}

/**
 * Show help message
 */
function showHelp() {
  console.log(`
🖼️  Partner Zone Image Optimizer

Usage: node optimize-partner-zone-images.js [options]

Options:
  --dry-run           Analyze images without making changes
  --backup            Create backup copies before optimizing
  --max-size=1500     Maximum width/height in pixels (default: 1500)
  --quality=85        JPEG quality 1-100 (default: 85)
  --help              Show this help message

Examples:
  node optimize-partner-zone-images.js --dry-run
  node optimize-partner-zone-images.js --backup --max-size=1200
  node optimize-partner-zone-images.js --quality=90
`);
}

/**
 * Create temporary directory
 */
function setupTempDir() {
  if (!fs.existsSync(config.tempDir)) {
    fs.mkdirSync(config.tempDir, { recursive: true });
  }
  console.log(`📁 Using temp directory: ${config.tempDir}`);
}

/**
 * Clean up temporary directory
 */
function cleanupTempDir() {
  if (fs.existsSync(config.tempDir)) {
    fs.rmSync(config.tempDir, { recursive: true, force: true });
    console.log('🧹 Cleaned up temporary files');
  }
}

/**
 * Get all partner zone image files from Firebase Storage
 */
async function getPartnerZoneImages() {
  console.log('🔍 Scanning Firebase Storage for partner zone images...');
  
  const [files] = await bucket.getFiles({
    prefix: config.partnerZonePrefix
  });
  
  // Filter for image files only
  const imageFiles = files.filter(file => {
    const ext = path.extname(file.name).toLowerCase();
    return config.supportedFormats.includes(ext);
  });
  
  console.log(`📸 Found ${imageFiles.length} partner zone images`);
  
  // Group by partner zone
  const byPartnerZone = {};
  for (const file of imageFiles) {
    const relativePath = file.name.replace(config.partnerZonePrefix, '');
    const partnerZone = relativePath.split('/')[0];
    
    if (!byPartnerZone[partnerZone]) {
      byPartnerZone[partnerZone] = [];
    }
    byPartnerZone[partnerZone].push(file);
  }
  
  console.log(`🗂️  Images distributed across ${Object.keys(byPartnerZone).length} partner zones:`);
  for (const [zone, images] of Object.entries(byPartnerZone)) {
    console.log(`  ${zone}: ${images.length} images`);
  }
  
  return { imageFiles, byPartnerZone };
}

/**
 * Analyze image file and get metadata
 */
async function analyzeImage(file) {
  try {
    const tempPath = path.join(config.tempDir, `temp_${Date.now()}_${path.basename(file.name)}`);
    
    // Download file to temp location
    await file.download({ destination: tempPath });
    
    // Get image metadata
    const metadata = await sharp(tempPath).metadata();
    const stats = fs.statSync(tempPath);
    
    // Clean up temp file
    fs.unlinkSync(tempPath);
    
    return {
      width: metadata.width,
      height: metadata.height,
      format: metadata.format,
      fileSize: stats.size,
      needsResize: metadata.width > config.maxSize || metadata.height > config.maxSize
    };
  } catch (error) {
    console.warn(`⚠️  Could not analyze ${file.name}: ${error.message}`);
    return null;
  }
}

/**
 * Optimize a single image
 */
async function optimizeImage(file, analysis) {
  const tempInputPath = path.join(config.tempDir, `input_${Date.now()}_${path.basename(file.name)}`);
  const tempOutputPath = path.join(config.tempDir, `output_${Date.now()}_${path.basename(file.name)}`);
  
  try {
    // Download original
    await file.download({ destination: tempInputPath });
    
    // Create Sharp instance
    let sharpInstance = sharp(tempInputPath);
    
    // Resize if needed
    if (analysis.needsResize) {
      sharpInstance = sharpInstance.resize(config.maxSize, config.maxSize, {
        fit: 'inside',
        withoutEnlargement: true
      });
    }
    
    // Apply format-specific optimizations
    const ext = path.extname(file.name).toLowerCase();
    if (ext === '.jpg' || ext === '.jpeg') {
      sharpInstance = sharpInstance.jpeg({
        quality: config.quality,
        progressive: true,
        mozjpeg: true
      });
    } else if (ext === '.png') {
      sharpInstance = sharpInstance.png({
        compressionLevel: config.pngCompressionLevel,
        progressive: true
      });
    } else if (ext === '.webp') {
      sharpInstance = sharpInstance.webp({
        quality: config.webpQuality,
        effort: 6
      });
    }
    
    // Process image
    await sharpInstance.toFile(tempOutputPath);
    
    // Get new file size
    const newStats = fs.statSync(tempOutputPath);
    const originalSize = analysis.fileSize;
    const newSize = newStats.size;
    const savings = ((originalSize - newSize) / originalSize * 100).toFixed(1);
    
    // Get new dimensions
    const newMetadata = await sharp(tempOutputPath).metadata();
    
    const result = {
      originalSize,
      newSize,
      savings: parseFloat(savings),
      originalDimensions: `${analysis.width}x${analysis.height}`,
      newDimensions: `${newMetadata.width}x${newMetadata.height}`,
      tempOutputPath
    };
    
    // Clean up input file
    fs.unlinkSync(tempInputPath);
    
    return result;
    
  } catch (error) {
    // Clean up on error
    if (fs.existsSync(tempInputPath)) fs.unlinkSync(tempInputPath);
    if (fs.existsSync(tempOutputPath)) fs.unlinkSync(tempOutputPath);
    throw error;
  }
}

/**
 * Upload optimized image back to storage
 */
async function uploadOptimizedImage(file, optimizedPath, createBackup = false) {
  try {
    // Create backup if requested
    if (createBackup) {
      const backupName = file.name.replace(/(\.[^.]+)$/, '.backup$1');
      await file.copy(backupName);
      console.log(`📋 Created backup: ${backupName}`);
    }
    
    // Upload optimized version
    const contentType = mime.lookup(file.name) || 'image/jpeg';
    await bucket.upload(optimizedPath, {
      destination: file.name,
      metadata: {
        contentType: contentType,
        cacheControl: 'public, max-age=31536000',
        metadata: {
          optimized: 'true',
          optimizedAt: new Date().toISOString(),
          originalSize: fs.statSync(optimizedPath).size.toString()
        }
      }
    });
    
    // Make sure it's still public
    await bucket.file(file.name).makePublic();
    
  } catch (error) {
    console.error(`❌ Failed to upload optimized ${file.name}:`, error.message);
    throw error;
  }
}

/**
 * Check if we're approaching Heroku timeout
 */
function checkTimeout(startTime) {
  const elapsed = (Date.now() - startTime) / 1000 / 60; // minutes
  return elapsed > config.timeoutMinutes;
}

/**
 * Get memory usage info
 */
function getMemoryUsage() {
  const usage = process.memoryUsage();
  return {
    rss: Math.round(usage.rss / 1024 / 1024), // MB
    heapUsed: Math.round(usage.heapUsed / 1024 / 1024), // MB
    heapTotal: Math.round(usage.heapTotal / 1024 / 1024), // MB
    external: Math.round(usage.external / 1024 / 1024) // MB
  };
}

/**
 * Process images in batches to manage memory on Heroku
 */
async function processImagesBatch(images, startIndex, batchSize, zoneName) {
  const batch = images.slice(startIndex, startIndex + batchSize);
  const results = {
    processed: 0,
    skipped: 0,
    errors: 0,
    totalOriginalSize: 0,
    totalNewSize: 0
  };

  for (let i = 0; i < batch.length; i++) {
    const file = batch[i];
    const fileName = path.basename(file.name);
    const globalIndex = startIndex + i + 1;
    
    console.log(`  📸 [${globalIndex}/${images.length}] Processing: ${fileName}`);
    
    try {
      // Analyze current image
      const analysis = await analyzeImage(file);
      if (!analysis) {
        results.skipped++;
        continue;
      }
      
      results.totalOriginalSize += analysis.fileSize;
      
      // Check if optimization is needed
      const sizeKB = (analysis.fileSize / 1024).toFixed(1);
      const needsOptimization = analysis.needsResize || analysis.fileSize > 500 * 1024; // > 500KB
      
      console.log(`    📏 Current: ${analysis.originalDimensions}, ${sizeKB}KB`);
      
      if (!needsOptimization) {
        console.log(`    ✅ Already optimized, skipping`);
        results.totalNewSize += analysis.fileSize;
        results.skipped++;
        continue;
      }
      
      if (config.dryRun) {
        console.log(`    🔍 [DRY RUN] Would optimize: resize=${analysis.needsResize}, compress=${analysis.fileSize > 500 * 1024}`);
        results.totalNewSize += analysis.fileSize * 0.7; // Estimate 30% savings
        results.processed++;
        continue;
      }
      
      // Optimize image
      const optimization = await optimizeImage(file, analysis);
      results.totalNewSize += optimization.newSize;
      
      const newSizeKB = (optimization.newSize / 1024).toFixed(1);
      console.log(`    ✨ Optimized: ${optimization.newDimensions}, ${newSizeKB}KB (${optimization.savings}% savings)`);
      
      // Upload optimized version
      await uploadOptimizedImage(file, optimization.tempOutputPath, config.createBackup);
      
      // Clean up temp file immediately
      fs.unlinkSync(optimization.tempOutputPath);
      
      results.processed++;
      
      // Force garbage collection between images on Heroku
      if (global.gc) {
        global.gc();
      }
      
    } catch (error) {
      console.error(`    ❌ Error processing ${fileName}: ${error.message}`);
      results.errors++;
    }
  }

  return results;
}

/**
 * Process a single partner zone
 */
async function processPartnerZone(zoneName, images, startTime) {
  console.log(`\n🏔️  Processing partner zone: ${zoneName} (${images.length} images)`);
  
  const results = {
    processed: 0,
    skipped: 0,
    errors: 0,
    totalOriginalSize: 0,
    totalNewSize: 0,
    totalSavings: 0
  };
  
  // Process images in batches to manage memory
  for (let startIndex = 0; startIndex < images.length; startIndex += config.batchSize) {
    // Check timeout before each batch
    if (checkTimeout(startTime)) {
      console.log(`⏰ Approaching Heroku timeout, stopping processing`);
      break;
    }
    
    const memory = getMemoryUsage();
    console.log(`  💾 Memory usage: ${memory.heapUsed}MB heap, ${memory.rss}MB RSS`);
    
    const batchResults = await processImagesBatch(images, startIndex, config.batchSize, zoneName);
    
    results.processed += batchResults.processed;
    results.skipped += batchResults.skipped;
    results.errors += batchResults.errors;
    results.totalOriginalSize += batchResults.totalOriginalSize;
    results.totalNewSize += batchResults.totalNewSize;
    
    // Small delay between batches to let memory settle
    await new Promise(resolve => setTimeout(resolve, 1000));
  }
  
  // Calculate total savings for this zone
  if (results.totalOriginalSize > 0) {
    results.totalSavings = ((results.totalOriginalSize - results.totalNewSize) / results.totalOriginalSize * 100);
  }
  
  console.log(`  📊 Zone summary: ${results.processed} optimized, ${results.skipped} skipped, ${results.errors} errors`);
  console.log(`  💾 Size reduction: ${(results.totalOriginalSize / 1024 / 1024).toFixed(1)}MB → ${(results.totalNewSize / 1024 / 1024).toFixed(1)}MB (${results.totalSavings.toFixed(1)}% savings)`);
  
  return results;
}

/**
 * Main function
 */
async function main() {
  const startTime = Date.now();
  
  try {
    console.log('🖼️  Partner Zone Image Optimizer (Heroku Edition)');
    console.log('==================================================\n');
    
    // Heroku-specific info
    const memory = getMemoryUsage();
    console.log('🏗️  Heroku Environment:');
    console.log(`  Initial memory: ${memory.heapUsed}MB heap, ${memory.rss}MB RSS`);
    console.log(`  Timeout limit: ${config.timeoutMinutes} minutes`);
    console.log(`  Batch size: ${config.batchSize} images`);
    console.log(`  Garbage collection: ${global.gc ? 'Enabled' : 'Disabled (use --expose-gc flag)'}`);
    console.log('');
    
    // Parse command line arguments
    parseArgs();
    
    console.log('⚙️  Configuration:');
    console.log(`  Max size: ${config.maxSize}px`);
    console.log(`  JPEG quality: ${config.quality}`);
    console.log(`  Dry run: ${config.dryRun ? 'Yes' : 'No'}`);
    console.log(`  Create backups: ${config.createBackup ? 'Yes' : 'No'}`);
    console.log('');
    
    // Setup
    setupTempDir();
    
    // Get all partner zone images
    const { imageFiles, byPartnerZone } = await getPartnerZoneImages();
    
    if (imageFiles.length === 0) {
      console.log('ℹ️  No partner zone images found');
      return;
    }
    
    // Process each partner zone
    const overallResults = {
      processed: 0,
      skipped: 0,
      errors: 0,
      totalOriginalSize: 0,
      totalNewSize: 0,
      zonesProcessed: 0,
      stoppedEarly: false
    };
    
    for (const [zoneName, images] of Object.entries(byPartnerZone)) {
      // Check timeout before each zone
      if (checkTimeout(startTime)) {
        console.log(`⏰ Approaching Heroku timeout, stopping early`);
        overallResults.stoppedEarly = true;
        break;
      }
      
      const zoneResults = await processPartnerZone(zoneName, images, startTime);
      
      overallResults.processed += zoneResults.processed;
      overallResults.skipped += zoneResults.skipped;
      overallResults.errors += zoneResults.errors;
      overallResults.totalOriginalSize += zoneResults.totalOriginalSize;
      overallResults.totalNewSize += zoneResults.totalNewSize;
      overallResults.zonesProcessed++;
    }
    
    // Final summary
    const overallSavings = overallResults.totalOriginalSize > 0 
      ? ((overallResults.totalOriginalSize - overallResults.totalNewSize) / overallResults.totalOriginalSize * 100)
      : 0;
    
    const elapsedMinutes = ((Date.now() - startTime) / 1000 / 60).toFixed(1);
    const finalMemory = getMemoryUsage();
    
    console.log('\n🎯 Overall Summary');
    console.log('==================');
    console.log(`Partner zones processed: ${overallResults.zonesProcessed}${Object.keys(byPartnerZone).length > overallResults.zonesProcessed ? ` of ${Object.keys(byPartnerZone).length}` : ''}`);
    console.log(`Images processed: ${overallResults.processed}`);
    console.log(`Images skipped: ${overallResults.skipped}`);
    console.log(`Errors: ${overallResults.errors}`);
    console.log(`Total size reduction: ${(overallResults.totalOriginalSize / 1024 / 1024).toFixed(1)}MB → ${(overallResults.totalNewSize / 1024 / 1024).toFixed(1)}MB`);
    console.log(`Overall savings: ${overallSavings.toFixed(1)}% (${((overallResults.totalOriginalSize - overallResults.totalNewSize) / 1024 / 1024).toFixed(1)}MB)`);
    console.log(`Processing time: ${elapsedMinutes} minutes`);
    console.log(`Final memory usage: ${finalMemory.heapUsed}MB heap, ${finalMemory.rss}MB RSS`);
    
    if (overallResults.stoppedEarly) {
      console.log('\n⏰ Processing stopped early due to Heroku timeout limit.');
      console.log('💡 Consider running the script again to continue with remaining images.');
      console.log('   The script will skip already optimized images automatically.');
    }
    
    if (config.dryRun) {
      console.log('\n💡 This was a dry run. Run without --dry-run to apply optimizations.');
    } else {
      console.log('\n✅ Optimization complete!');
    }
    
  } catch (error) {
    console.error('❌ Fatal error:', error);
    process.exit(1);
  } finally {
    cleanupTempDir();
  }
}

// Run the script
main(); 