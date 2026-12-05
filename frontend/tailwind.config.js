/** @type {import('tailwindcss').Config} */
export default {
  content: ['./index.html', './src/**/*.{ts,tsx}'],
  theme: {
    extend: {
      colors: {
        bg: '#F5F6F2',
        surface: '#FFFFFF',
        ink: { DEFAULT: '#17201C', muted: '#4A5550' },
        border: { DEFAULT: '#DCE0DA', strong: '#C9CFC8' },
        primary: { DEFAULT: '#1E6A4C', soft: '#E4F0EA' },
        info: { DEFAULT: '#1F4E94', soft: '#EAF0FA' }, // uncertainty only
        warn: { DEFAULT: '#6E3410', soft: '#FBEBDD' },
        neutral: { soft: '#ECEEE9' },
      },
      borderRadius: { card: '16px', btn: '14px' },
      fontFamily: { sans: ['"Atkinson Hyperlegible"', 'system-ui', 'sans-serif'] },
      fontSize: {
        sm: ['15px', '1.4'], base: ['17px', '1.5'], lg: ['19px', '1.4'], xl: ['22px', '1.3'], '2xl': ['26px', '1.25'],
      },
      minHeight: { tap: '44px' },
      minWidth: { tap: '44px' },
    },
  },
  plugins: [],
};
