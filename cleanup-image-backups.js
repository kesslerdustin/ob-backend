/**
 * Script to clean up backup files created by partner zone image optimization
 * Usage: node cleanup-image-backups.js [--dry-run] [--confirm]
 * 
 * This script finds and deletes backup files (.backup.ext) created during image optimization.
 */

require('dotenv').config();
const admin = require('firebase-admin');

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
  dryRun: false,
  requireConfirmation: true,
  partnerZonePrefix: 'partner-zones/',
  backupPattern: /\.backup\./i // Matches files with .backup. in the name
};

/**
 * Parse command line arguments
 */
function parseArgs() {
  const args = process.argv.slice(2);
  
  for (const arg of args) {
    if (arg === '--dry-run') {
      config.dryRun = true;
    } else if (arg === '--confirm' || arg === '--yes') {
      config.requireConfirmation = false;
    } else if (arg === '--help') {
      showHelp();
      process.exit(0);
    }
  }
}

/**
 * Show help message
 */
function showHelp() {
  console.log(`
🗑️  Partner Zone Backup Cleanup Tool

Usage: node cleanup-image-backups.js [options]

Options:
  --dry-run       Show what would be deleted without actually deleting
  --confirm       Skip confirmation prompt (use with caution!)
  --help          Show this help message

Examples:
  node cleanup-image-backups.js --dry-run    # Preview what would be deleted
  node cleanup-image-backups.js              # Interactive deletion with confirmation
  node cleanup-image-backups.js --confirm    # Delete all backups without prompting

Safety Features:
  - Dry run mode to preview changes
  - Interactive confirmation by default
  - Only targets files with .backup. in filename
  - Detailed logging of all operations
`);
}

/**
 * Get memory usage info
 */
function getMemoryUsage() {
  const usage = process.memoryUsage();
  return {
    rss: Math.round(usage.rss / 1024 / 1024), // MB
    heapUsed: Math.round(usage.heapUsed / 1024 / 1024), // MB
  };
}

/**
 * Find all backup files in partner zones
 */
async function findBackupFiles() {
  console.log('🔍 Scanning Firebase Storage for backup files...');
  
  const [files] = await bucket.getFiles({
    prefix: config.partnerZonePrefix
  });
  
  // Filter for backup files only
  const backupFiles = files.filter(file => {
    return config.backupPattern.test(file.name);
  });
  
  console.log(`📁 Found ${backupFiles.length} backup files`);
  
  if (backupFiles.length === 0) {
    return { backupFiles: [], byPartnerZone: {} };
  }
  
  // Group by partner zone for organized reporting
  const byPartnerZone = {};
  let totalSize = 0;
  
  for (const file of backupFiles) {
    const relativePath = file.name.replace(config.partnerZonePrefix, '');
    const partnerZone = relativePath.split('/')[0];
    
    if (!byPartnerZone[partnerZone]) {
      byPartnerZone[partnerZone] = [];
    }
    
    // Get file metadata
    try {
      const [metadata] = await file.getMetadata();
      const fileSize = parseInt(metadata.size) || 0;
      totalSize += fileSize;
      
      byPartnerZone[partnerZone].push({
        file,
        name: file.name,
        size: fileSize,
        sizeKB: Math.round(fileSize / 1024),
        relativePath: relativePath
      });
    } catch (error) {
      console.warn(`⚠️ Could not get metadata for ${file.name}: ${error.message}`);
      byPartnerZone[partnerZone].push({
        file,
        name: file.name,
        size: 0,
        sizeKB: 0,
        relativePath: relativePath
      });
    }
  }
  
  console.log(`🗂️  Backup files distributed across ${Object.keys(byPartnerZone).length} partner zones:`);
  for (const [zone, files] of Object.entries(byPartnerZone)) {
    const zoneSize = files.reduce((sum, f) => sum + f.size, 0);
    const zoneSizeMB = (zoneSize / 1024 / 1024).toFixed(1);
    console.log(`  ${zone}: ${files.length} files (${zoneSizeMB}MB)`);
  }
  
  const totalSizeMB = (totalSize / 1024 / 1024).toFixed(1);
  console.log(`📊 Total backup size: ${totalSizeMB}MB`);
  
  return { backupFiles, byPartnerZone, totalSize };
}

/**
 * Prompt user for confirmation
 */
function askForConfirmation(backupCount, totalSizeMB) {
  return new Promise((resolve) => {
    const readline = require('readline').createInterface({
      input: process.stdin,
      output: process.stdout
    });
    
    console.log(`\n⚠️  You are about to delete ${backupCount} backup files (${totalSizeMB}MB total).`);
    console.log('This action cannot be undone.');
    console.log('');
    
    readline.question('Are you sure you want to proceed? (yes/no): ', (answer) => {
      readline.close();
      resolve(answer.toLowerCase() === 'yes' || answer.toLowerCase() === 'y');
    });
  });
}

/**
 * Delete backup files
 */
async function deleteBackupFiles(byPartnerZone) {
  console.log('\n🗑️  Starting backup cleanup...');
  
  const results = {
    deleted: 0,
    errors: 0,
    totalSize: 0
  };
  
  for (const [zoneName, files] of Object.entries(byPartnerZone)) {
    console.log(`\n📁 Cleaning up ${zoneName} (${files.length} backup files):`);
    
    for (let i = 0; i < files.length; i++) {
      const fileInfo = files[i];
      const fileName = fileInfo.relativePath.split('/').pop(); // Just the filename
      
      console.log(`  🗑️  [${i + 1}/${files.length}] Deleting: ${fileName} (${fileInfo.sizeKB}KB)`);
      
      try {
        if (!config.dryRun) {
          await fileInfo.file.delete();
        }
        
        results.deleted++;
        results.totalSize += fileInfo.size;
        
        if (config.dryRun) {
          console.log(`    🔍 [DRY RUN] Would delete: ${fileInfo.name}`);
        } else {
          console.log(`    ✅ Deleted successfully`);
        }
        
      } catch (error) {
        console.error(`    ❌ Error deleting ${fileName}: ${error.message}`);
        results.errors++;
      }
    }
    
    const memory = getMemoryUsage();
    console.log(`  💾 Memory usage: ${memory.heapUsed}MB heap, ${memory.rss}MB RSS`);
  }
  
  return results;
}

/**
 * Main function
 */
async function main() {
  try {
    console.log('🗑️  Partner Zone Backup Cleanup Tool');
    console.log('=====================================\n');
    
    // Parse command line arguments
    parseArgs();
    
    const memory = getMemoryUsage();
    console.log('⚙️  Configuration:');
    console.log(`  Dry run: ${config.dryRun ? 'Yes' : 'No'}`);
    console.log(`  Require confirmation: ${config.requireConfirmation ? 'Yes' : 'No'}`);
    console.log(`  Initial memory: ${memory.heapUsed}MB heap, ${memory.rss}MB RSS`);
    console.log('');
    
    // Find all backup files
    const { backupFiles, byPartnerZone, totalSize } = await findBackupFiles();
    
    if (backupFiles.length === 0) {
      console.log('✅ No backup files found. Storage is clean!');
      return;
    }
    
    const totalSizeMB = (totalSize / 1024 / 1024).toFixed(1);
    
    // Show detailed list if not too many files
    if (backupFiles.length <= 20) {
      console.log('\n📋 Backup files found:');
      for (const [zone, files] of Object.entries(byPartnerZone)) {
        console.log(`\n  ${zone}:`);
        for (const fileInfo of files) {
          const fileName = fileInfo.relativePath.split('/').pop();
          console.log(`    • ${fileName} (${fileInfo.sizeKB}KB)`);
        }
      }
    }
    
    // Ask for confirmation unless skipped
    if (!config.dryRun && config.requireConfirmation) {
      const confirmed = await askForConfirmation(backupFiles.length, totalSizeMB);
      if (!confirmed) {
        console.log('❌ Operation cancelled by user.');
        return;
      }
    }
    
    // Delete the backup files
    const results = await deleteBackupFiles(byPartnerZone);
    
    // Final summary
    const finalMemory = getMemoryUsage();
    const freedSpaceMB = (results.totalSize / 1024 / 1024).toFixed(1);
    
    console.log('\n🎯 Cleanup Summary');
    console.log('==================');
    console.log(`Files processed: ${results.deleted}`);
    console.log(`Errors: ${results.errors}`);
    console.log(`Space freed: ${freedSpaceMB}MB`);
    console.log(`Final memory usage: ${finalMemory.heapUsed}MB heap, ${finalMemory.rss}MB RSS`);
    
    if (config.dryRun) {
      console.log('\n💡 This was a dry run. Run without --dry-run to actually delete the backup files.');
    } else if (results.deleted > 0) {
      console.log('\n✅ Backup cleanup completed successfully!');
      console.log(`💾 Freed up ${freedSpaceMB}MB of storage space.`);
    }
    
    if (results.errors > 0) {
      console.log(`\n⚠️  ${results.errors} files could not be deleted. Check the error messages above.`);
    }
    
  } catch (error) {
    console.error('❌ Fatal error:', error);
    process.exit(1);
  }
}

// Run the script
main(); 