// SPDX-License-Identifier: MIT
pragma solidity ^0.8.20;

/**
 * @title PackedUserOperation
 * @notice ERC-4337 v0.7 UserOperation struct
 */
struct PackedUserOperation {
    address sender;
    uint256 nonce;
    bytes initCode;
    bytes callData;
    bytes32 accountGasLimits;
    uint256 preVerificationGas;
    bytes32 gasFees;
    bytes paymasterAndData;
    bytes signature;
}

library UserOperationLib {
    function unpackVerificationGasLimit(PackedUserOperation calldata userOp) internal pure returns (uint256) {
        return uint256(bytes32(userOp.accountGasLimits) >> 128);
    }

    function unpackCallGasLimit(PackedUserOperation calldata userOp) internal pure returns (uint256) {
        return uint256(uint128(bytes16(bytes32(userOp.accountGasLimits << 128))));
    }

    function unpackMaxPriorityFeePerGas(PackedUserOperation calldata userOp) internal pure returns (uint256) {
        return uint256(bytes32(userOp.gasFees) >> 128);
    }

    function unpackMaxFeePerGas(PackedUserOperation calldata userOp) internal pure returns (uint256) {
        return uint256(uint128(bytes16(bytes32(userOp.gasFees << 128))));
    }

    function getPaymaster(PackedUserOperation calldata userOp) internal pure returns (address) {
        if (userOp.paymasterAndData.length < 20) {
            return address(0);
        }
        return address(bytes20(userOp.paymasterAndData[:20]));
    }
}
