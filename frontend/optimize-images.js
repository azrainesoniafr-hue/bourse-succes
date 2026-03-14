const sharp = require('sharp');
const fs = require('fs');
const path = require('path');

/**
 * Script to optimize the background.png image
 * Converts to WebP format and creates multiple sizes
 */

const inputPath = path.join(__dirname, 'src', 'background.png');
const outputDir = path.join(__dirname, 'src', 'assets');

// Create assets directory if it doesn't exist
if (!fs.existsSync(outputDir)) {
    fs.mkdirSync(outputDir, { recursive: true });
}

async function optimizeImage() {
    console.log('🖼️  Optimizing background image...');

    try {
        // Check if input file exists
        if (!fs.existsSync(inputPath)) {
            console.error(`❌ Input file not found: ${inputPath}`);
            return;
        }

        const metadata = await sharp(inputPath).metadata();
        console.log(`📊 Original size: ${(fs.statSync(inputPath).size / 1024 / 1024).toFixed(2)} MB`);
        console.log(`📐 Dimensions: ${metadata.width}x${metadata.height}`);

        // Create optimized WebP version (high quality)
        const webpPath = path.join(outputDir, 'background.webp');
        await sharp(inputPath)
            .webp({ quality: 85, effort: 6 })
            .toFile(webpPath);

        const webpSize = fs.statSync(webpPath).size;
        console.log(`✅ Created WebP: ${(webpSize / 1024 / 1024).toFixed(2)} MB (${((1 - webpSize / fs.statSync(inputPath).size) * 100).toFixed(1)}% reduction)`);

        // Create thumbnail for faster initial load (blurred placeholder)
        const thumbPath = path.join(outputDir, 'background-thumb.webp');
        await sharp(inputPath)
            .resize(50, null, { fit: 'inside' })
            .webp({ quality: 60 })
            .blur(2)
            .toFile(thumbPath);

        console.log(`✅ Created thumbnail: ${(fs.statSync(thumbPath).size / 1024).toFixed(2)} KB`);

        // Create optimized PNG version (fallback for older browsers)
        const pngPath = path.join(outputDir, 'background-optimized.png');
        await sharp(inputPath)
            .png({
                quality: 85,
                compressionLevel: 9,
                palette: true
            })
            .toFile(pngPath);

        const pngSize = fs.statSync(pngPath).size;
        console.log(`✅ Created optimized PNG: ${(pngSize / 1024 / 1024).toFixed(2)} MB (${((1 - pngSize / fs.statSync(inputPath).size) * 100).toFixed(1)}% reduction)`);

        console.log('\n📝 Next steps:');
        console.log('1. Update your CSS/components to use the WebP version');
        console.log('2. Use the <picture> element for browser compatibility:');
        console.log(`
    <picture>
      <source srcset="/assets/background.webp" type="image/webp">
      <img src="/assets/background-optimized.png" alt="Background" />
    </picture>
    `);
        console.log('3. Consider lazy loading the background image');
        console.log('4. Use the thumbnail for progressive loading (blur-up effect)');

    } catch (error) {
        console.error('❌ Error optimizing image:', error.message);
        console.log('\n💡 Tip: You may need to install sharp first:');
        console.log('   npm install --save-dev sharp');
    }
}

optimizeImage();
