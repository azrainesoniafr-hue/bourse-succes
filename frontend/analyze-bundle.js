const fs = require('fs');
const path = require('path');

/**
 * Bundle Size Analyzer
 * Analyzes the production build and reports bundle sizes
 */

const buildDir = path.join(__dirname, 'build', 'static', 'js');

function formatBytes(bytes) {
    if (bytes === 0) return '0 Bytes';
    const k = 1024;
    const sizes = ['Bytes', 'KB', 'MB'];
    const i = Math.floor(Math.log(bytes) / Math.log(k));
    return Math.round((bytes / Math.pow(k, i)) * 100) / 100 + ' ' + sizes[i];
}

function analyzeBundle() {
    console.log('\n📊 Bundle Size Analysis\n');
    console.log('='.repeat(60));

    if (!fs.existsSync(buildDir)) {
        console.log('❌ Build directory not found!');
        console.log('Please run "npm run build" first.\n');
        return;
    }

    const files = fs.readdirSync(buildDir)
        .filter(file => file.endsWith('.js'))
        .map(file => {
            const filePath = path.join(buildDir, file);
            const stats = fs.statSync(filePath);
            return {
                name: file,
                size: stats.size,
                type: file.includes('.chunk.') ? 'chunk' :
                    file.includes('main.') ? 'main' :
                        file.includes('runtime') ? 'runtime' : 'other'
            };
        })
        .sort((a, b) => b.size - a.size);

    let totalSize = 0;
    const chunks = {
        main: [],
        runtime: [],
        chunks: [],
        other: []
    };

    files.forEach(file => {
        totalSize += file.size;
        if (file.type === 'main') chunks.main.push(file);
        else if (file.type === 'runtime') chunks.runtime.push(file);
        else if (file.type === 'chunk') chunks.chunks.push(file);
        else chunks.other.push(file);
    });

    console.log('\n📦 Main Bundle:');
    chunks.main.forEach(f => {
        console.log(`   ${f.name.padEnd(50)} ${formatBytes(f.size).padStart(10)}`);
    });

    if (chunks.runtime.length > 0) {
        console.log('\n⚙️  Runtime:');
        chunks.runtime.forEach(f => {
            console.log(`   ${f.name.padEnd(50)} ${formatBytes(f.size).padStart(10)}`);
        });
    }

    if (chunks.chunks.length > 0) {
        console.log('\n🧩 Code Split Chunks (lazy loaded):');
        chunks.chunks.forEach(f => {
            console.log(`   ${f.name.padEnd(50)} ${formatBytes(f.size).padStart(10)}`);
        });
    }

    if (chunks.other.length > 0) {
        console.log('\n📄 Other:');
        chunks.other.forEach(f => {
            console.log(`   ${f.name.padEnd(50)} ${formatBytes(f.size).padStart(10)}`);
        });
    }

    console.log('\n' + '='.repeat(60));
    console.log(`📊 Total JavaScript: ${formatBytes(totalSize)}`);

    // Calculate initial bundle size (what loads on first page load)
    const initialBundleSize = chunks.main.reduce((sum, f) => sum + f.size, 0) +
        chunks.runtime.reduce((sum, f) => sum + f.size, 0);

    console.log(`🚀 Initial Bundle (First Load): ${formatBytes(initialBundleSize)}`);
    console.log(`📦 Lazy Loaded Chunks: ${formatBytes(totalSize - initialBundleSize)}`);

    // Estimate gzipped size (typically ~30% of original)
    const estimatedGzipped = Math.round(initialBundleSize * 0.3);
    console.log(`🗜️  Estimated Gzipped: ${formatBytes(estimatedGzipped)}`);

    console.log('\n' + '='.repeat(60));

    // Performance assessment
    console.log('\n🎯 Performance Assessment:\n');

    if (initialBundleSize < 300 * 1024) {
        console.log('   ✅ EXCELLENT - Initial bundle is very small!');
    } else if (initialBundleSize < 500 * 1024) {
        console.log('   ✅ GOOD - Initial bundle size is acceptable');
    } else if (initialBundleSize < 800 * 1024) {
        console.log('   ⚠️  OK - Initial bundle could be smaller');
    } else {
        console.log('   ❌ NEEDS IMPROVEMENT - Initial bundle is too large');
    }

    const chunkCount = chunks.chunks.length;
    if (chunkCount > 5) {
        console.log('   ✅ EXCELLENT - Good code splitting detected!');
    } else if (chunkCount > 0) {
        console.log('   ✅ GOOD - Some code splitting in place');
    } else {
        console.log('   ⚠️  Consider implementing code splitting');
    }

    console.log('\n💡 Recommendations:\n');

    if (initialBundleSize > 500 * 1024) {
        console.log('   • Consider more aggressive code splitting');
        console.log('   • Analyze large dependencies with webpack-bundle-analyzer');
    }

    if (chunkCount === 0) {
        console.log('   • Implement React.lazy() for route-based code splitting');
    }

    console.log('   • Enable gzip/brotli compression on your server');
    console.log('   • Use a CDN for faster global delivery');
    console.log('   • Monitor bundle size with each deployment\n');

    // Check CSS files
    const cssDir = path.join(__dirname, 'build', 'static', 'css');
    if (fs.existsSync(cssDir)) {
        const cssFiles = fs.readdirSync(cssDir)
            .filter(file => file.endsWith('.css'))
            .map(file => {
                const filePath = path.join(cssDir, file);
                const stats = fs.statSync(filePath);
                return { name: file, size: stats.size };
            });

        if (cssFiles.length > 0) {
            console.log('🎨 CSS Files:\n');
            let totalCSS = 0;
            cssFiles.forEach(f => {
                totalCSS += f.size;
                console.log(`   ${f.name.padEnd(50)} ${formatBytes(f.size).padStart(10)}`);
            });
            console.log(`\n   Total CSS: ${formatBytes(totalCSS)}\n`);
        }
    }

    console.log('='.repeat(60));
    console.log('\n✅ Analysis complete!\n');
    console.log('Next steps:');
    console.log('  1. Serve the build: npx serve -s build -l 3000');
    console.log('  2. Test with Lighthouse in Chrome DevTools');
    console.log('  3. Check Network tab for actual transferred sizes\n');
}

analyzeBundle();
