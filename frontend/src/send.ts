// Some proxies refuse PUT, PATCH and DELETE, so those travel as POST and the backend reads the method from a header.
export function send(url: string, init: RequestInit & { method: string; headers: Record<string, string> }): Promise<Response> {
  if (init.method === 'GET' || init.method === 'POST') return fetch(url, init)
  return fetch(url, { ...init, method: 'POST', headers: { ...init.headers, 'X-HTTP-Method-Override': init.method } })
}
