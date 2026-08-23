// Account Abstraction Service (Viem + Permissionless.js + Custom ERC-4337 v0.7)

import {
  createPublicClient,
  http,
  defineChain,
  parseAbi,
  type Account,
} from 'viem';
import { Web3AuthService, WalletType } from './web3AuthService';
import { api } from './api';
import defaultAddresses from '../contracts/addresses.json';

export let addresses = { ...defaultAddresses };

export function updateAddresses(newAddresses: Partial<typeof defaultAddresses>) {
  addresses = { ...addresses, ...newAddresses };
  AccountAbstractionService.clearCache();
}


export const RPC_URL = (import.meta as any).env?.VITE_POLYGON_RPC_URL || 'http://localhost:8545';
export const BUNDLER_URL = (import.meta as any).env?.VITE_BUNDLER_URL || 'http://localhost:8545';
export const PAYMASTER_URL = (import.meta as any).env?.VITE_PAYMASTER_URL || 'http://localhost:8545';


export const polygonLaunchpadLocal = defineChain({
  id: 31337,
  name: 'Polygon Launchpad Local',
  nativeCurrency: { name: 'POL', symbol: 'POL', decimals: 18 },
  rpcUrls: {
    default: { http: [RPC_URL] },
    public: { http: [RPC_URL] },
  },
});

export const publicClient = createPublicClient({
  chain: polygonLaunchpadLocal,
  transport: http(RPC_URL),
});


const factoryAbi = parseAbi([
  'function getAddress(address owner, uint256 salt) view returns (address)',
  'function createAccount(address owner, uint256 salt) returns (address)',
]);

export interface SmartAccountState {
  smartAccountAddress: `0x${string}`;
  ownerAddress: `0x${string}`;
  isDeployed: boolean;
  signer: Account;
  walletType: WalletType;
  username?: string;
}

export class AccountAbstractionService {
  private static cachedState: SmartAccountState | null = null;
  private static addressCache: Map<string, `0x${string}`> = new Map();
  private static listeners: Array<(state: SmartAccountState) => void> = [];

  /**
   * Calculate or query the exact CREATE2 counterfactual address from SimpleAccountFactory
   */
  public static async computeCounterfactualAddress(
    owner: `0x${string}`,
    salt: bigint = 0n
  ): Promise<`0x${string}`> {
    const cacheKey = `${owner.toLowerCase()}_${salt}`;
    if (this.addressCache.has(cacheKey)) {
      return this.addressCache.get(cacheKey)!;
    }

    // 1. Try on-chain readContract if factory address is set
    try {
      if (addresses.accountFactory && addresses.accountFactory !== '0x0000000000000000000000000000000000000000') {
        const onChainAddr = await publicClient.readContract({
          address: addresses.accountFactory as `0x${string}`,
          abi: factoryAbi,
          functionName: 'getAddress',
          args: [owner, salt],
        });
        if (onChainAddr && onChainAddr !== '0x0000000000000000000000000000000000000000') {
          const result = onChainAddr as `0x${string}`;
          this.addressCache.set(cacheKey, result);
          return result;
        }
      }
    } catch (e) {
      console.warn('onChain readContract getAddress warning:', e);
    }

    // 2. Query backend prediction market deploy endpoint
    try {
      const res = await api.deploySmartAccount(owner);
      if (res && res.account) {
        const result = res.account as `0x${string}`;
        this.addressCache.set(cacheKey, result);
        return result;
      }
    } catch (e) {
      console.warn('api.deploySmartAccount getAddress fallback warning:', e);
    }

    return owner;
  }

  /**
   * Get or initialize the Smart Account for the active user session
   */
  public static async getSmartAccount(): Promise<SmartAccountState | null> {
    const signer = Web3AuthService.getAccount();
    if (signer == null) {
      return null
    }

    const ownerAddress = signer.address;
    const smartAccountAddress = await this.computeCounterfactualAddress(ownerAddress, 0n);

    let isDeployed = false;
    try {
      const code = await publicClient.getBytecode({ address: smartAccountAddress });
      isDeployed = Boolean(code && code !== '0x');
    } catch {
      isDeployed = false;
    }

    const authState = Web3AuthService.getState();

    this.cachedState = {
      smartAccountAddress,
      ownerAddress,
      isDeployed,
      signer,
      walletType: authState.walletType,
      username: authState.username,
    };

    this.notifyState();
    return this.cachedState;
  }

  /**
   * Ensure that the Smart Account is deployed on-chain via the factory before trading.
   */
  public static async ensureAccountDeployed(owner: `0x${string}`): Promise<`0x${string}`> {
    try {
      const res = await api.deploySmartAccount(owner);
      if (res && res.account) {
        const deployedAddr = res.account as `0x${string}`;
        this.addressCache.set(`${owner.toLowerCase()}_0`, deployedAddr);
        if (this.cachedState && this.cachedState.ownerAddress.toLowerCase() === owner.toLowerCase()) {
          this.cachedState.smartAccountAddress = deployedAddr;
          this.cachedState.isDeployed = true;
          this.notifyState();
        }
        return deployedAddr;
      }
    } catch (err) {
      console.warn('Deploy smart account API error:', err);
    }

    return this.computeCounterfactualAddress(owner, 0n);
  }


  /**
   * Connect via Web3Auth and derive smart account
   */
  public static async connectWeb3AuthWallet(): Promise<SmartAccountState | null> {
    const account = await Web3AuthService.connect();
    if (account) {
      this.cachedState = null;
      return this.getSmartAccount();
    }
    return null;
  }

  /**
   * Connect Injected / MetaMask wallet and derive smart account
   */
  public static async connectInjectedWallet(): Promise<SmartAccountState | null> {
    const account = await Web3AuthService.connectInjected();
    if (account) {
      this.cachedState = null;
      return this.getSmartAccount();
    }
    return null;
  }

  public static onStateChange(callback: (state: SmartAccountState) => void): () => void {
    this.listeners.push(callback);
    if (this.cachedState) {
      callback(this.cachedState);
    }
    return () => {
      this.listeners = this.listeners.filter((l) => l !== callback);
    };
  }

  public static clearCache() {
    this.cachedState = null;
    this.addressCache.clear();
  }

  private static notifyState() {
    if (!this.cachedState) return;
    for (const listener of this.listeners) {
      try {
        listener(this.cachedState);
      } catch (err) {
        console.error('SmartAccount state listener error:', err);
      }
    }
  }
}
