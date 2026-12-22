/** Met en forme les passages `entre accents graves` des messages (commandes, variables). */
export function RichText({ text }: { text: string }) {
  return text.split('`').map((part, index) => (index % 2 ? <code key={index}>{part}</code> : part))
}
