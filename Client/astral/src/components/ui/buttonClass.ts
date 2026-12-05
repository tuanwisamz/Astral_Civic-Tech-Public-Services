export type ButtonVariant = 'primary' | 'secondary' | 'quiet'

// Primary is the one yellow action on a screen ("yellow means act here").
const VARIANTS: Record<ButtonVariant, string> = {
  primary: 'bg-marking text-asphalt hover:bg-[#e2b500] font-semibold',
  secondary: 'bg-kerb text-asphalt border border-asphalt hover:bg-concrete font-medium',
  quiet: 'text-asphalt underline underline-offset-4 decoration-hairline hover:decoration-asphalt font-medium',
}

/** Button styling for links and other elements that should look like a Button. */
export const buttonClass = (variant: ButtonVariant = 'secondary', extra = '') =>
  `inline-flex min-h-11 items-center justify-center gap-2 rounded px-4 text-base disabled:cursor-not-allowed disabled:opacity-50 ${VARIANTS[variant]} ${extra}`
