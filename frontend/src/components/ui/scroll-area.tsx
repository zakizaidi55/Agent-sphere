import { cn } from '@/lib/utils'
import * as React from 'react'

export function ScrollArea({ className, ...props }: React.ComponentProps<'div'>) {
  return (
    <div className={cn('overflow-auto', className)} {...props} />
  )
}
