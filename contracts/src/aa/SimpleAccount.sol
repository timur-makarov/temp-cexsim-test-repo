// SPDX-License-Identifier: MIT
pragma solidity ^0.8.20;

import "./IAccount.sol";
import "./IEntryPoint.sol";
import "./PackedUserOperation.sol";

/**
 * @title SimpleAccount
 * @notice ERC-4337 Smart Account wallet with single EOA owner and batch execution support.
 */
contract SimpleAccount is IAccount {
    address public immutable owner;
    IEntryPoint public immutable entryPoint;

    // ERC-1271 magic value
    bytes4 internal constant MAGICVALUE = 0x1626ba7e;

    event SimpleAccountInitialized(IEntryPoint indexed entryPoint, address indexed owner);

    modifier onlyEntryPointOrOwner() {
        require(
            msg.sender == address(entryPoint) || msg.sender == owner,
            "SimpleAccount: only entryPoint or owner"
        );
        _;
    }

    constructor(IEntryPoint _entryPoint, address _owner) {
        require(address(_entryPoint) != address(0), "SimpleAccount: invalid entryPoint");
        require(_owner != address(0), "SimpleAccount: invalid owner");
        entryPoint = _entryPoint;
        owner = _owner;
        emit SimpleAccountInitialized(_entryPoint, _owner);
    }

    receive() external payable {}

    /**
     * @inheritdoc IAccount
     */
    function validateUserOp(
        PackedUserOperation calldata userOp,
        bytes32 userOpHash,
        uint256 missingAccountFunds
    ) external override returns (uint256 validationData) {
        require(msg.sender == address(entryPoint), "SimpleAccount: caller not EntryPoint");

        // Validate signature
        bytes32 ethSignedMessageHash = keccak256(
            abi.encodePacked("\x19Ethereum Signed Message:\n32", userOpHash)
        );
        address recovered = recoverSigner(ethSignedMessageHash, userOp.signature);
        if (recovered != owner) {
            // Also try direct hash recovery
            address directRecovered = recoverSigner(userOpHash, userOp.signature);
            if (directRecovered != owner) {
                return 1; // SIG_VALIDATION_FAILED
            }
        }

        // Pay missing funds to EntryPoint
        if (missingAccountFunds > 0) {
            (bool success, ) = payable(msg.sender).call{
                value: missingAccountFunds,
                gas: type(uint256).max
            }("");
            (success);
        }

        return 0; // Success
    }

    /**
     * @notice Execute a transaction (called by EntryPoint or owner).
     */
    function execute(
        address dest,
        uint256 value,
        bytes calldata func
    ) external onlyEntryPointOrOwner returns (bytes memory) {
        (bool success, bytes memory result) = dest.call{value: value}(func);
        if (!success) {
            assembly {
                revert(add(result, 32), mload(result))
            }
        }
        return result;
    }

    /**
     * @notice Execute a sequence of transactions in batch.
     */
    function executeBatch(
        address[] calldata dest,
        uint256[] calldata value,
        bytes[] calldata func
    ) external onlyEntryPointOrOwner returns (bytes[] memory) {
        require(
            dest.length == func.length && (value.length == 0 || value.length == func.length),
            "SimpleAccount: wrong array lengths"
        );
        bytes[] memory results = new bytes[](dest.length);
        for (uint256 i = 0; i < dest.length; i++) {
            uint256 val = value.length == 0 ? 0 : value[i];
            (bool success, bytes memory result) = dest[i].call{value: val}(func[i]);
            if (!success) {
                assembly {
                    revert(add(result, 32), mload(result))
                }
            }
            results[i] = result;
        }
        return results;
    }

    /**
     * @notice ERC-1271 signature validation
     */
    function isValidSignature(
        bytes32 hash,
        bytes memory signature
    ) external view returns (bytes4 magicValue) {
        bytes32 ethSignedMessageHash = keccak256(
            abi.encodePacked("\x19Ethereum Signed Message:\n32", hash)
        );
        address recovered = recoverSigner(ethSignedMessageHash, signature);
        if (recovered == owner || recoverSigner(hash, signature) == owner) {
            return MAGICVALUE;
        }
        return 0xffffffff;
    }

    function recoverSigner(bytes32 hash, bytes memory signature) internal pure returns (address) {
        if (signature.length != 65) {
            return address(0);
        }
        bytes32 r;
        bytes32 s;
        uint8 v;
        assembly {
            r := mload(add(signature, 0x20))
            s := mload(add(signature, 0x40))
            v := byte(0, mload(add(signature, 0x60)))
        }
        if (v < 27) {
            v += 27;
        }
        if (v != 27 && v != 28) {
            return address(0);
        }
        return ecrecover(hash, v, r, s);
    }
}
